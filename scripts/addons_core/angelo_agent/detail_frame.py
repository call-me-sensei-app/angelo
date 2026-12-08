# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panels modifier's frame kept right as the object's transform moves into its mesh (doc/angelo/detail_kit.rst).

A panels modifier holds the object's world axes at enrollment in its Axis X/Y/Z inputs (``detail_nodes.FRAME``) and
reads no live transform, so moving, turning or scaling the object carries the detail with it. Blender keeps the frame
itself at every operation of its own that would break it, at the moment it makes the change, and changes this
module's record with it (``detail_evidence``): Apply Transform, Affect Only Origins and the operations sharing its
container, the copies and Duplicate Modifier, a group assigned to a modifier, a modifier removed.

What is left here (``on_update`` in ``detail_frame_life``, for the updated objects that hold panels or a record; the
native query finds them):

* a pending entry (a group assigned where Blender could not place it) takes the object's world axes as the graph
  that reported the update evaluates them, once that pose is admissible;
* a script's own apply (its vertices and matrix changed together) is reported when the samples show it, never
  followed: endpoint samples cannot tell it from an edit batched with a matching scale;
* every other frame keeps its live axes: a frame is never reset from a record, and an unreadable record, an entry
  that does not match its axes or a modifier the record lacks only rewrites the record to what is live.

Each record stores the object's own matrix, a few mesh positions and each panels modifier's axes by
``persistent_uid`` (``detail_frame_record``'s schema). One object's failure is reported and never stops the others.
"""

import json

import numpy as np

import bpy

from . import detail_evidence as evidence
from .detail_frame_record import (VERSION, admissible, observation_text, parse, same_axes, same_samples,
                                  sample_indices, sampled_change)

TAG = "angelo_detail_frame"   # On a panels node group: its modifier's Axis X/Y/Z are a frame this module keeps.
SEEN = "angelo_detail_seen"   # On the object: the record (detail_frame_record's schema).
BASIS = "angelo_detail_basis"    # On the object: its own matrix's top three rows at the last update (12 floats), kept
# apart from SEEN so a move or turn rewrites 12 numbers, not the whole record.
_state = {"parsed": {}, "logged": set(), "reads": 0, "visits": 0, "full": 0, "scans": 0, "seen_updates": 0,
          "records": None, "tagged": False, "failures": []}
_pending = {}   # Only updates held by a modal. Original IDs, never evaluated objects or a depsgraph.
_bindings = {}   # session_uid -> the mesh and parent the record was last checked against, in this session only.


def _local_mesh(obj):
    return obj.type == "MESH" and obj.library is None and obj.override_library is None


def tagged(group):
    """A panels group: its tag a true int or boolean (Blender's own frame keeping tests the same)."""
    value = group.get(TAG)
    return type(value) in (bool, int) and bool(value)


def _frames(obj):
    """(usable, unusable): each panels modifier whose three axis inputs are generated constant vectors paired with
    their socket IDs, and the uids of panels modifiers whose are not (missing after an interface edit, or read from
    an attribute); Blender's own frame keeping tells them apart the same way."""
    from . import detail_nodes
    usable, unusable = [], []
    for mod in obj.modifiers:
        if mod.type != "NODES" or mod.node_group is None or not tagged(mod.node_group):
            continue
        sockets = {}
        for item in mod.node_group.interface.items_tree:
            if item.item_type == "SOCKET" and item.in_out == "INPUT":
                sockets.setdefault(item.name, item)   # The first of a name, as Blender's own frame keeping.
        if all(getattr(sockets.get(name), "socket_type", None) == "NodeSocketVector" for name in detail_nodes.FRAME):
            ids = {name: sockets[name].identifier for name in sockets}
            if _generated(mod, ids):
                usable.append((mod, ids))
                continue
        unusable.append(str(mod.persistent_uid))
    return usable, unusable


def _generated(mod, ids):
    """Each axis input generated for this modifier, holding 3 floats and reading them (not an attribute)."""
    from . import detail_nodes
    try:
        for name in detail_nodes.FRAME:
            value = getattr(mod.properties.inputs, ids[name])
            if len(value.value) != 3 or getattr(value, "type", None) not in ("VALUE", "FALLBACK"):
                return False
        return True
    except (AttributeError, KeyError, TypeError):
        return False


def frame_mods(obj):
    return [mod for mod, _ in _frames(obj)[0]]


def holders():
    """An explicit inventory of local objects with readable panels, including objects outside the active graph."""
    _state["reads"] += 1
    groups = [group for group in bpy.data.node_groups if tagged(group)]
    users = bpy.data.user_map(subset=groups, value_types={"OBJECT"}) if groups else {}
    found = {obj for objects in users.values() for obj in objects if _local_mesh(obj) and frame_mods(obj)}
    return tuple(sorted(found, key=lambda obj: obj.name))


def _inputs(mod):
    ids = {}
    for item in mod.node_group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT":
            ids.setdefault(item.name, item.identifier)   # The first of a name, as _frames and Blender read them.
    return ids


def _axes(mod, ids=None):
    from . import detail_nodes
    if ids is None:
        ids = _inputs(mod)
    return np.array([list(getattr(mod.properties.inputs, ids[name]).value) for name in detail_nodes.FRAME]).T


def _set_axes(obj, mod, ids, axes):
    from . import detail_nodes
    for column, name in enumerate(detail_nodes.FRAME):
        getattr(mod.properties.inputs, ids[name]).value = tuple(float(v) for v in axes[:, column])
    obj.update_tag()


def _samples(mesh):
    count = len(mesh.vertices)
    return [list(mesh.vertices[i].co) for i in sample_indices(count)], count


def _binding(obj):
    """The mesh and parent space a record's samples are read in: inference never crosses a change of either."""
    parent = obj.parent
    if parent is None:
        return obj.data.session_uid, None
    return (obj.data.session_uid, (parent.session_uid, obj.parent_type, obj.parent_bone,
                                   tuple(value for row in obj.matrix_parent_inverse for value in row)))


def _write(obj, entries, samples=None):
    """The record now: the object's own matrix, its mesh, the samples and ``entries`` ({uid: entry text})."""
    record = {"r": VERSION, **observation_text(obj.matrix_basis, obj.data.name_full, samples or _samples(obj.data)),
              "mods": entries}
    text = json.dumps(record)
    if obj.get(SEEN) != text:
        obj[SEEN] = text
        _state["records"] = True
    _keep_basis(obj)
    _bindings[obj.session_uid] = _binding(obj)


def _keep_basis(obj):
    basis = obj.matrix_basis
    rows = (*basis[0], *basis[1], *basis[2])
    stored = obj.get(BASIS)
    if not hasattr(stored, "to_list") or tuple(stored.to_list()) != rows:
        obj[BASIS] = rows


def _basis(obj, observation):
    """The last observed matrix: the kept one when valid, else the observation's."""
    stored = obj.get(BASIS)
    if hasattr(stored, "to_list") and len(stored) == 12:
        values = np.asarray(stored.to_list(), dtype=np.float64)
        if np.isfinite(values).all():
            return np.vstack([values.reshape(3, 4), [0.0, 0.0, 0.0, 1.0]])
    return observation["b"]


def _parsed(raw):
    """Parse and validate once per distinct saved text. A byte-valued property is no record."""
    if not isinstance(raw, str):
        return None
    cache = _state["parsed"]
    if raw not in cache:
        if len(cache) >= 4096:
            cache.clear()
        cache[raw] = parse(raw)
    return cache[raw]


def _entry_text(axes):
    return {"a": [list(map(float, row)) for row in np.asarray(axes, dtype=np.float64)]}


def _saved_entry(entry):
    """A parsed entry as the schema writes it (carried unchanged)."""
    text = {"p": True} if entry["p"] else _entry_text(entry["a"])
    if entry["s"] is not None:
        own = entry["s"]
        text["s"] = observation_text(own["b"], own["m"], (own["v"], own["n"]))
    return text


def record(obj):
    """The object's record now, every usable panels modifier's live axes in it (Add, after settling any change);
    the entries of panels modifiers whose inputs are unavailable are carried as they were."""
    if _local_mesh(obj):
        usable, unusable = _frames(obj)
        seen = _parsed(obj.get(SEEN))
        entries = {key: _saved_entry(seen["mods"][key]) for key in unusable
                   if seen is not None and key in seen["mods"]}
        entries.update({str(mod.persistent_uid): _entry_text(_axes(mod, ids)) for mod, ids in usable})
        _write(obj, entries)


def settle(obj):
    """Check ``obj`` now (before Add records its whole stack), so a change not yet followed is followed first."""
    if _local_mesh(obj) and (SEEN in obj or BASIS in obj):
        _follow(obj, True, None)


def _report(obj, error):
    key = (getattr(obj, "session_uid", None), str(error))
    if key not in _state["logged"]:   # Once per object and failure in a session, not on every update.
        _state["logged"].add(key)
        _state["failures"] = (_state["failures"] + [(getattr(obj, "name", "?"), str(error))])[-32:]
        print("Angelo Detail Kit: frame check of %s failed: %s" % (getattr(obj, "name", "?"), error))


def _placement(obj, depsgraph):
    """The object's world axes as ``depsgraph`` evaluates it (the graph that reported it, or the one held work was
    reported by), or, with ``None`` (Add's own settle), the context's when the object is in its view layer; None when
    that graph does not evaluate the object (an original is no placement) or with ``False`` (no graph)."""
    if depsgraph is False:
        return None
    if depsgraph is None:
        try:
            layer = bpy.context.view_layer
            if layer is None or layer.objects.get(obj.name) != obj:
                return None
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except (AttributeError, RuntimeError, ReferenceError):
            return None
    try:
        evaluated = obj.evaluated_get(depsgraph)
        if not evaluated.is_evaluated:
            return None
        return np.array(evaluated.matrix_world)[:3, :3]
    except (RuntimeError, ReferenceError, AttributeError):
        return None


APPLY_SEEN = ("its mesh and matrix changed together, possibly a script's own apply; it was not followed and the "
              "panels keep their frame (bpy.ops.object.transform_apply keeps it)")


def _report_unfollowed(obj, observation, live_samples):
    """A combined mesh and matrix change the samples fit (``sampled_change``, possibly a script's own apply, or on a
    flat mesh an ambiguous one) is reported, never followed: endpoint samples cannot tell it from an edit batched with
    a matching scale, and miss what they do not sample, so only Blender's operators change a frame."""
    if (observation is None or _bindings.get(obj.session_uid) != _binding(obj)
            or observation["m"] != obj.data.name_full or observation["n"] != live_samples[1]):
        return
    change = sampled_change(_basis(obj, observation), np.array(obj.matrix_basis), observation["v"],
                            live_samples[0])
    if change is not None:
        _report(obj, APPLY_SEEN)


def _quiet(obj, seen):
    """A move, turn or scale alone (no geometry update): the record still describes the mesh and holds nothing
    pending, so only the kept matrix follows."""
    if seen is None or not seen["whole"] or not seen["mods"] or any(
            entry["p"] or entry["s"] is not None for entry in seen["mods"].values()):
        return False   # Something to decide (an entry unread, missing, pending or of its own state): a full check.
    if not same_samples(seen["obs"], obj.data.name_full, _samples(obj.data)):
        return False
    _keep_basis(obj)
    _bindings[obj.session_uid] = _binding(obj)
    return True


def _check(obj, usable, unusable, seen, depsgraph):
    """Decide each usable frame (see the module's docstring), then write the axes and the record together. The
    entries of panels modifiers whose inputs are unavailable are carried as they were."""
    live = [(mod, ids, _axes(mod, ids)) for mod, ids in usable]
    samples = _samples(obj.data)
    observation = seen["obs"] if seen is not None else None
    keys = {str(mod.persistent_uid) for mod, _ids, _axes_now in live} | set(unusable)
    if (seen is not None and seen["whole"] and set(seen["mods"]) == keys
            and same_samples(observation, obj.data.name_full, samples) and all(
                not (entry := seen["mods"][str(mod.persistent_uid)])["p"] and entry["s"] is None
                and same_axes(axes, entry["a"]) for mod, _ids, axes in live)):
        _keep_basis(obj)   # Consistent, entry for entry: only the kept matrix follows a move or turn.
        _bindings[obj.session_uid] = _binding(obj)
        return
    _state["full"] += 1
    if not same_samples(observation, obj.data.name_full, samples):
        _report_unfollowed(obj, observation, samples)
    writes = []
    entries = {key: _saved_entry(seen["mods"][key]) for key in unusable
               if seen is not None and key in seen["mods"]}
    for mod, ids, axes in live:
        key = str(mod.persistent_uid)
        entry = seen["mods"].get(key) if seen is not None else None
        if entry is not None and entry["p"]:
            world = _placement(obj, depsgraph)
            if world is None or not admissible(world):
                entries[key] = {"p": True}   # Still pending until a graph places it with an admissible pose.
                continue
            writes.append((mod, ids, world))
            entries[key] = _entry_text(world)
        else:
            entries[key] = _entry_text(axes)   # Every other frame is kept as it is live.
    _commit(obj, live, writes, entries, samples)


def _commit(obj, live, writes, entries, samples):
    """Write the new axes and the record together, or restore the old axes, record and kept matrix."""
    kept = {mod.persistent_uid: axes for mod, _ids, axes in live}
    saved = {key: (value.to_list() if hasattr(value, "to_list") else value)   # Values, not live wrappers.
             for key, value in ((key, obj.get(key)) for key in (SEEN, BASIS))}
    try:
        for mod, ids, axes in writes:
            _set_axes(obj, mod, ids, axes)
        _write(obj, entries, samples)
    except Exception:
        for mod, ids, _axes_now in writes:
            try:
                _set_axes(obj, mod, ids, kept[mod.persistent_uid])
            except Exception as error:
                _report(obj, "restoring a frame failed: %s" % error)
        for key, value in saved.items():
            try:
                if value is None:
                    obj.pop(key, None)
                else:
                    obj[key] = value
            except Exception as error:
                _report(obj, "restoring the frame record failed: %s" % error)
        raise
    evidence.forget_dev_keys(obj)


def _retire(obj):
    for key in (SEEN, BASIS):
        if key in obj:
            del obj[key]
    _bindings.pop(obj.session_uid, None)
    evidence.retire(obj)


def _follow(obj, geometry, depsgraph):
    if obj.library is not None or obj.override_library is not None:
        return
    if obj.type != "MESH":
        _retire(obj)   # Converted to another type: no panels frame is kept there.
        return
    raw = obj.get(SEEN)
    seen = _parsed(raw)
    if raw is not None and seen is None:
        _report(obj, "unreadable saved frame record; the panels keep their frames")
    if not geometry and _quiet(obj, seen):
        _state["visits"] += 1
        return
    usable, unusable = _frames(obj)
    if not usable:
        if not unusable:
            _retire(obj)   # No panels left: no bookkeeping.
        return   # A panels modifier whose inputs are unavailable keeps its saved state until they return.
    _state["visits"] += 1
    _check(obj, usable, unusable, seen, depsgraph)


def register():
    from . import detail_frame_life
    detail_frame_life.register()


def unregister():
    from . import detail_frame_life
    detail_frame_life.unregister()
