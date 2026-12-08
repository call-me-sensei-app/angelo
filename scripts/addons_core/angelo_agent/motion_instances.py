# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The world boxes of what a motion read's instancers make (``motion_facts``): Blender's own instance list, at most
``MAX_INSTANCES`` a frame, each box through its matrix (split out of motion_facts, which it serves)."""

from .object_bounds import GEOMETRY_TYPES

MAX_INSTANCES = 10000  # Instances read per frame (Blender's iteration about 9 us each, the boxes 1 us).
PADDED = frozenset({"CURVE", "SURFACE", "FONT"})  # Evaluated boxes that add each point's radius.


def instance_boxes(depsgraph, instancers):
    """``({top session_uid: [world box of its instances]}, {top session_uids whose instances were not all read})``:
    what the instancers among the parts make (Geometry Nodes, collection, particle, vertex and face instances), as
    Blender's own instance list gives them (``depsgraph.object_instances``), at most ``MAX_INSTANCES``. An object's
    own box leaves its instances out. Each instance's box is its object's box through its matrix, the exact
    axis-aligned box of the eight corners (centre through the matrix, half extents through its absolute rotation
    part), for all of a top's instances at once (corner by corner in Python took 60 us an instance, 10,000 more than
    the whole budget; Blender's own iteration costs about 9 us of it)."""
    if not instancers:
        return {}, set()
    import numpy
    matrices, count = {}, 0
    for instance in depsgraph.object_instances:
        if not instance.is_instance or instance.parent is None:
            continue
        key = instancers.get(instance.parent.original.session_uid)
        if key is None:
            continue
        box = _local_box(instance.object)  # Per instance: the iterator reuses one object for other geometry.
        if box is None:
            continue
        count += 1
        if count > MAX_INSTANCES:
            return {}, set(instancers.values())
        rows = matrices.setdefault(key, ([], []))
        rows[0].append(instance.matrix_world.copy())  # The iterator's own memory, the next instance's next.
        rows[1].append(box)
    found = {}
    for key, (rows, boxes) in matrices.items():
        array, local_boxes = numpy.array(rows, dtype=numpy.float64), numpy.array(boxes, dtype=numpy.float64)
        rotation = array[:, :3, :3]
        centre = numpy.einsum("nij,nj->ni", rotation, local_boxes[:, 0]) + array[:, :3, 3]
        half = numpy.einsum("nij,nj->ni", numpy.abs(rotation), local_boxes[:, 1])
        found[key] = [[(centre - half).min(0).tolist(), (centre + half).max(0).tolist()]]
    return found, set()


def _local_box(obj):
    """``(centre, half extents)`` of ``obj``'s own box in its space, or None for an object without geometry. A curve
    object's is its original's, as ``object_bounds.world_bounds`` reads it: the evaluated one adds each point's
    radius (otherwise a curve in a collection instance read 1 m wider on every side)."""
    if obj.type not in GEOMETRY_TYPES:
        return None
    original = obj.original if obj.type in PADDED and obj.original is not None else obj
    box = original.bound_box  # Blender's box from its minimum and maximum: corner 0 and corner 6.
    first, last = tuple(box[0]), tuple(box[6])
    low, high = [min(pair) for pair in zip(first, last)], [max(pair) for pair in zip(first, last)]
    return [(a + b) / 2 for a, b in zip(low, high)], [(b - a) / 2 for a, b in zip(low, high)]
