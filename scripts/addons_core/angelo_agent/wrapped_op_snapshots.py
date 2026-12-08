# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The before and after snapshots a wrapped operation's checks and receipt read (doc/angelo/wrapped_ops.rst, "The
runner"; the agent-verbs design, Part E revisions 2 and 7).

One snapshot of the stage, taken by ``take`` before and after the operator runs, so every check sees the same facts
and stays cheap. Every name in it is the staged object's name, which is also what the operator and the checks'
``parameters`` were given:

* ``target``: the target's facts (below); ``created``: the facts of each object the stage did not hold before, in
  name order (only ``after`` has any); ``handles``: ``{staged name: facts}`` for every handle.
* facts: ``name``, ``type``, ``digest`` (of every family ``families`` reads: data, transforms, stacks, groups,
  slots, custom properties, visibility, animation, NLA, pose and pose-bone extras; never the frame), ``modifiers``
  ``[[name, type], ...]``, ``children`` (names);
  for a mesh also ``base`` and ``evaluated`` counts (``vertices``, ``edges``, ``faces``, ``triangles``),
  ``open_edges`` (non-manifold: boundary or shared by more than two faces), ``volume`` (evaluated, when closed, else
  None), ``bounds`` (world-space ``[min, max]``) and ``uv_maps``.
* ``objects``: ``{name: {"type", "digest", "families", "parent", "collections"}}`` for every object in the stage
  scene (``families``: ``{family: digest}``, what the runner compares a written object's declared families with);
  ``actions``: ``{name: {"digest", "users"}}``; ``collections``: the stage scene's collection names;
  ``armatures``: ``{name: {"bones", "constraints"}}`` for every armature among them.
* A declaration's ``facts(objects)`` adds its own keys (an operation-specific fact such as a scatter's instance
  counts), given ``{"target", "handles", "created"}`` as staged objects; it may not replace these.

A fact the runner cannot read is left out, never guessed: a check that needs it reports ``unknown``.
"""

import hashlib
import json

import bpy

from . import operator_state
from .refusal_codes import RefusalError

SHARED = ("target", "created", "handles", "objects", "actions", "collections", "armatures")
CURVE_TYPES = frozenset({"CURVE", "SURFACE", "FONT", "CURVES"})


def _keys(action):
    """Every key of an Action (Blender 5's layered Actions, through their channelbags), read in bulk: each curve's
    positions and both handles (float64 bytes) and interpolations."""
    import numpy
    rows = []
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", ()):
                for curve in bag.fcurves:
                    points = curve.keyframe_points
                    values = numpy.empty(len(points) * 6, dtype=numpy.float64)   # co, then both handles.
                    modes = numpy.empty(len(points), dtype=numpy.int64)
                    if len(points):
                        for index, name in enumerate(("co", "handle_left", "handle_right")):
                            pairs = numpy.empty(len(points) * 2, dtype=numpy.float64)
                            points.foreach_get(name, pairs)
                            values[index * len(points) * 2:(index + 1) * len(points) * 2] = pairs
                        points.foreach_get("interpolation", modes)
                    rows.append((curve.data_path, curve.array_index, values.tobytes(), modes.tobytes()))
    return sorted(rows, key=lambda row: (row[0], row[1]))


def action_digest(action):
    digest = hashlib.blake2b(digest_size=16)
    for path, index, values, modes in _keys(action):
        digest.update(repr((path, index)).encode() + values + modes)
    return digest.hexdigest()


def _hash(value):
    return hashlib.blake2b(json.dumps(value, sort_keys=True, default=str).encode(), digest_size=16).hexdigest()


def _rna(block):
    from .program_dependencies import _rna_values, fingerprint_budget
    return _rna_values(block, budget=fingerprint_budget())


def _animation(owner):
    data = getattr(owner, "animation_data", None)
    if data is None:
        return None
    slot = getattr(data, "action_slot", None)
    return [data.action.name if data.action else None, action_digest(data.action) if data.action else None,
            slot.identifier if slot is not None else None, len(data.drivers), data.use_tweak_mode]


def _nla(owner):
    data = getattr(owner, "animation_data", None)
    if data is None:
        return []
    return [[track.name, track.mute, track.is_solo, [[strip.name, strip.action.name if strip.action else None,
                                                       action_digest(strip.action) if strip.action else None,
                                                       strip.frame_start, strip.frame_end, strip.blend_type,
                                                       strip.influence, strip.extrapolation, strip.mute]
                                                      for strip in track.strips]] for track in data.nla_tracks]


def _data(obj):
    data = obj.data
    if data is None:
        return None
    if obj.type == "MESH":
        digest = hashlib.blake2b(digest_size=16)
        operator_state._mesh(data, digest)
        operator_state._shape_keys(getattr(data, "shape_keys", None), digest)
        return digest.hexdigest()
    return _hash(_rna(data))   # Every setting commit's data swap carries (an armature's bones, collections and all).


def _pose_parts(obj):
    """``(carried, kept)``: per bone, the constraint settings commit's ``pose_constraints`` carries (the keys
    ``program_transfers._settings`` writes, read through ``_rna_values``), and everything else a run must leave as it
    was: each constraint's name, type and order, its settings commit cannot write (nested structs, collections such
    as an Armature constraint's targets, read-only and UI fields), the bone's custom properties and custom shape."""
    from .program_dependencies import _rna_values, fingerprint_budget
    from .program_transfers import _settings
    budget = fingerprint_budget()
    carried, kept = {}, {}
    for bone in obj.pose.bones:
        settings, rest = [], []
        for item in bone.constraints:
            values, written = _rna_values(item, budget=budget), _settings(item)
            settings.append({key: value for key, value in values.items() if key in written})
            rest.append([item.name, item.type, {key: value for key, value in values.items() if key not in written}])
        carried[bone.name] = settings
        kept[bone.name] = [rest, {key: operator_state._property(bone[key]) for key in bone.keys()},
                           bone.custom_shape_transform.name if bone.custom_shape_transform else None]
    return carried, kept


def families(obj):
    """``{family: digest}`` of everything a run could change on ``obj``, split the way the commit carries it (data,
    transforms, modifiers, vertex groups, materials, animation, NLA, pose) and what it never carries for a wrapped
    kind (object constraints, custom properties, visibility; a pose bone's constraint stack, custom
    properties and custom shape: ``_pose_parts``)."""
    from .program_fields import transform_values
    rows = {
        "transforms": [transform_values(obj), obj.parent.name if obj.parent else None, obj.parent_type,
                       obj.parent_bone, [tuple(row) for row in obj.matrix_parent_inverse]],
        "constraints": [operator_state._constraint_values(item) for item in obj.constraints],
        "modifiers": [[item.name, item.type, _rna(item)] for item in getattr(obj, "modifiers", ())],
        "vertex_groups": [[group.name, bool(group.lock_weight)] for group in getattr(obj, "vertex_groups", ())],
        "materials": [[slot.link, slot.material.name if slot.material else None]
                      for slot in getattr(obj, "material_slots", ())] + [getattr(obj, "active_material_index", 0)],
        "properties": {key: operator_state._property(obj[key]) for key in obj.keys()},   # By content, groups too.
        "visibility": [obj.hide_viewport, obj.hide_render, obj.hide_select],
        "data": _data(obj),
        "animation": [_animation(obj), _animation(obj.data) if obj.data is not None else None],
        "nla_stack": [_nla(obj), _nla(obj.data) if obj.data is not None else []],
    }
    if obj.pose is not None:
        rows["pose"] = [[bone.name, bone.rotation_mode] + [tuple(getattr(bone, name))
                                                          for name in operator_state.POSE_CHANNELS]
                        for bone in obj.pose.bones]
        rows["pose_constraints"], rows["pose_extras"] = _pose_parts(obj)
    return {name: value if isinstance(value, str) else _hash(value) for name, value in rows.items()}


def digest(obj):
    """One digest of every family (``families``): what a read object must keep exactly."""
    return _hash(sorted(families(obj).items()))


def _mesh_counts(mesh):
    mesh.calc_loop_triangles()
    return {"vertices": len(mesh.vertices), "edges": len(mesh.edges), "faces": len(mesh.polygons),
            "triangles": len(mesh.loop_triangles)}


def _array(collection, attribute, dtype, width=1):
    import numpy
    values = numpy.empty(len(collection) * width, dtype=dtype)
    if len(collection):
        collection.foreach_get(attribute, values)
    return values.reshape(-1, width) if width > 1 else values


def _mesh_facts(obj, depsgraph):
    """Counts, open edges, closed volume, world bounds and UV maps: whole-array reads, no per-element Python."""
    import numpy
    facts = {"base": _mesh_counts(obj.data), "uv_maps": [layer.name for layer in obj.data.uv_layers]}
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        facts["evaluated"] = _mesh_counts(mesh)
        loops_per_edge = numpy.bincount(_array(mesh.loops, "edge_index", numpy.int64), minlength=len(mesh.edges))
        facts["open_edges"] = int(numpy.count_nonzero(loops_per_edge != 2))   # Boundary, or more than two faces.
        matrix = numpy.array(evaluated.matrix_world, dtype=numpy.float64)
        points = _array(mesh.vertices, "co", numpy.float64, 3)
        points = points @ matrix[:3, :3].T + matrix[:3, 3]
        facts["bounds"] = [points.min(axis=0).tolist(), points.max(axis=0).tolist()] if len(points) else None
        facts["volume"] = None
        if facts["open_edges"] == 0 and len(mesh.loop_triangles):
            a, b, c = (points[corner] for corner in _array(mesh.loop_triangles, "vertices", numpy.int64, 3).T)
            facts["volume"] = float(abs(numpy.einsum("ij,ij->i", a, numpy.cross(b, c)).sum()) / 6.0)
    finally:
        evaluated.to_mesh_clear()
    return facts


def facts(obj, depsgraph, digests):
    result = {"name": obj.name, "type": obj.type, "digest": digests(obj),
              "modifiers": [[item.name, item.type] for item in getattr(obj, "modifiers", ())],
              "children": sorted(child.name for child in obj.children)}
    if obj.type == "MESH":
        result.update(_mesh_facts(obj, depsgraph))
    return result


def take(context, target, handles, before=None, extra=None):
    """The stage's snapshot. ``handles``: ``{staged name: object}``; ``before``: the earlier snapshot (its object
    names tell what is new); ``extra``: the declaration's ``facts`` function, or None."""
    scene = context.scene
    depsgraph = context.view_layer.depsgraph
    depsgraph.update()
    objects = sorted(scene.objects, key=lambda item: item.name)
    seen = {}

    def kinds(obj):   # Once per object per snapshot: an armature's families read every bone and channel.
        key = obj.session_uid
        if key not in seen:
            seen[key] = families(obj)
        return seen[key]

    def digests(obj):
        return _hash(sorted(kinds(obj).items()))

    known = set(before["objects"]) if before else {item.name for item in objects}
    created = [item for item in objects if item.name not in known]
    snapshot = {
        "target": facts(target, depsgraph, digests),
        "handles": {name: facts(obj, depsgraph, digests) for name, obj in handles.items()},
        "created": [facts(item, depsgraph, digests) for item in created],
        "objects": {item.name: {"type": item.type, "digest": digests(item), "families": kinds(item),
                                "parent": item.parent.name if item.parent else None,
                                "collections": sorted(collection.name for collection in item.users_collection)}
                    for item in objects},
        "collections": sorted(collection.name for collection in scene.collection.children_recursive),
        "armatures": {item.name: {"bones": len(item.data.bones),
                                  "constraints": sum(len(bone.constraints) for bone in item.pose.bones)}
                      for item in objects if item.type == "ARMATURE" and item.pose is not None},
    }
    used = {item.animation_data.action for item in objects if item.animation_data and item.animation_data.action}
    used.update(block for block in bpy.data.actions if block in context.owned_ids)
    snapshot["actions"] = {block.name: {"digest": action_digest(block), "users": block.users}
                           for block in sorted(used, key=lambda block: block.name)}
    if extra is not None:
        try:
            own = extra({"target": target, "handles": dict(handles), "created": created})
        except Exception as error:   # noqa: BLE001  A lane's function; the program reports it, nothing commits.
            raise RefusalError("A wrapped operation's facts could not be read: %s: %s"
                               % (type(error).__name__, str(error)[:200]), code="INTERNAL_ERROR") from None
        if not isinstance(own, dict) or set(own) & set(SHARED):
            raise RefusalError("A wrapped operation's own facts are a dict that adds keys, never replaces %s"
                               % ", ".join(SHARED), code="INTERNAL_ERROR")
        snapshot.update(own)
    return snapshot
