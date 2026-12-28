# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How big an asset is when a scatter instances it (``scatter_system``; doc/angelo/scatter.rst, "Layers and rules").

An instance draws the asset's evaluated geometry in the asset's own space, nested instances included: a Geometry
Nodes object's instances, and the collection an Empty instances (Object Info hands that over as a collection
instance). ``corners`` bounds all of it, following every level of instancing with its transforms: mesh
vertices, point clouds and curves widened by their drawn radius, and an object's own evaluated bounds for what the
geometry API does not place (a volume, Grease Pencil layers with their transforms). A component that cannot be
measured where it sits (a volume or Grease Pencil inside nested instances) makes the size unknown (``Unmeasurable``)
rather than smaller than it is. None means the asset draws nothing at all.

Within ``cached()`` (one request: the width check, spacing and culling of one scatter) each asset is measured once.
Instances are moved in bounded batches, so an asset with millions of nested instances never needs one huge array.
"""

import contextlib
import contextvars

import numpy as np

import bpy
from . import mesh_buffers

COMPONENTS = ("mesh", "pointcloud", "curves")
DEFAULT_RADIUS = {"pointcloud": 0.01, "curves": 0.01}   # Blender's radius where the attribute is absent.
DEPTH = 16       # Levels of instancing followed; a deeper or circular chain stops there.
BATCH = 65536    # Instances moved at once.
_CACHE = contextvars.ContextVar("scatter_bounds_cache", default=None)


class Unmeasurable(Exception):
    """An asset draws geometry whose extent cannot be read (the message names it)."""


@contextlib.contextmanager
def cached():
    """Measure each asset once for the duration (one scatter request)."""
    token = _CACHE.set({})
    try:
        yield
    finally:
        _CACHE.reset(token)


def _attribute(part, name, width):
    attribute = part.attributes.get(name) if part is not None else None
    if attribute is None or not len(attribute.data):
        return None
    values = np.zeros(len(attribute.data) * width, dtype=np.float64)
    attribute.data.foreach_get("vector" if width == 3 else "value", values)
    return values.reshape(-1, 3) if width == 3 else values


def _values(part, name, default, count):
    """A per-curve attribute as a numpy array, ``default`` when the curves do not have it."""
    attribute = part.attributes.get(name)
    if attribute is None or len(attribute.data) != count:
        return np.full(count, default)
    return np.array([item.value for item in attribute.data])


def _curve_hull(part, positions, radius):
    """Points whose box holds every curve as drawn, beyond its control points: Bezier handles, and for a
    Catmull-Rom curve the handles of the Bezier each of its segments equals (a point +/- a sixth of the step from
    the point before it to the point after it; an open curve's ends repeat their point). Poly and NURBS curves stay
    within their control points. Each comes with the radius it can be drawn at there: a Catmull-Rom curve
    interpolates its radius the same way, so its segment's radius handles bound it too; a Bezier handle takes its
    curve's largest radius (Blender interpolates a Bezier segment's radius between its ends only). ``(points, radii)`` or None
    for geometry that is not curves."""
    offsets = getattr(part, "curve_offset_data", None)
    if offsets is None or len(offsets) < 2:
        return None
    offsets = np.array([item.value for item in offsets], dtype=np.int64)
    count = len(offsets) - 1
    types = _values(part, "curve_type", 0, count)   # 0 is Catmull-Rom, the default curve type.
    cyclic = _values(part, "cyclic", False, count).astype(bool)
    curve_of = np.repeat(np.arange(count), np.diff(offsets))
    # A Bezier segment's radius is interpolated between its two ends, not with its handles, so a handle drawn near
    # one end can carry the other end's radius: each handle gets its curve's largest radius.
    widest = np.full(len(positions), np.abs(radius).max(initial=0.0))
    if len(curve_of) == len(positions) and len(positions):
        widest = np.zeros(count)
        np.maximum.at(widest, curve_of, np.abs(radius))
        widest = widest[curve_of]
    extra = [(handle, widest) for handle in (_attribute(part, "handle_left", 3), _attribute(part, "handle_right", 3))
             if handle is not None and len(handle) == len(positions)]
    if len(curve_of) == len(positions):
        index = np.arange(len(positions))
        start, end, loop = offsets[curve_of], offsets[curve_of + 1] - 1, cyclic[curve_of]
        before = np.where(index > start, index - 1, np.where(loop, end, index))
        after = np.where(index < end, index + 1, np.where(loop, start, index))
        rom = types[curve_of] == 0
        step = (positions[after] - positions[before])[rom] / 6.0
        swell = np.abs(radius[after] - radius[before])[rom] / 6.0   # The radius's own segment handles.
        reach = np.abs(radius[rom]) + swell
        extra += [(positions[rom] + step, reach), (positions[rom] - step, reach)]
    if not extra:
        return None
    return np.concatenate([points for points, _r in extra]), np.concatenate([np.abs(r) for _p, r in extra])


def _drawn(part, default_radius=0.0):
    """The box around a mesh, point cloud, curves or Grease Pencil drawing as drawn, widened by each point's drawn
    radius (Blender's default where the attribute is absent; curves by their hull: ``_curve_hull``); None when it
    has no points."""
    positions = _attribute(part, "position", 3)
    if positions is None:
        return None
    radius = _attribute(part, "radius", 1)
    if radius is None or len(radius) != len(positions):
        radius = np.full(len(positions), default_radius)
    reach = np.abs(radius)[:, None]
    lo, hi = (positions - reach).min(axis=0), (positions + reach).max(axis=0)
    hull = _curve_hull(part, positions, radius)
    if hull is not None and len(hull[0]):
        points, radii = hull
        lo, hi = np.minimum(lo, (points - radii[:, None]).min(axis=0)), \
            np.maximum(hi, (points + radii[:, None]).max(axis=0))
    return lo, hi


def _merge(box, other):
    if other is None:
        return box
    return other if box is None else (np.minimum(box[0], other[0]), np.maximum(box[1], other[1]))


def _box_points(lo, hi):
    return np.array([(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])


def _moved(box, matrices, rows=None):
    """The box around ``box`` moved by each of ``matrices`` (n, 4, 4; only ``rows`` of them when given), gathered and
    moved in batches so no array grows with the instance count."""
    corners = np.concatenate([_box_points(*box), np.ones((8, 1))], axis=1)
    count = len(matrices) if rows is None else len(rows)
    out = None
    for start in range(0, count, BATCH):
        part = matrices[start:start + BATCH] if rows is None else matrices[rows[start:start + BATCH]]
        moved = np.einsum("nij,kj->nki", part, corners)[..., :3].reshape(-1, 3)
        out = _merge(out, (moved.min(axis=0), moved.max(axis=0)))
    return out


def _matrices(cloud):
    values = np.zeros(len(cloud.points) * 16, dtype=np.float64)
    cloud.attributes["instance_transform"].data.foreach_get("value", values)
    return values.reshape(-1, 4, 4).transpose(0, 2, 1)   # Stored by column.


def _picks(cloud):
    values = np.zeros(len(cloud.points), dtype=np.int32)
    cloud.attributes[".reference_index"].data.foreach_get("value", values)
    return values


def _geometry_box(geometry, depsgraph, depth, owner):
    box = None
    for name in COMPONENTS:
        box = _merge(box, _drawn(getattr(geometry, name, None), DEFAULT_RADIUS.get(name, 0.0)))
    if depth > 0 and (getattr(geometry, "volume", None) is not None
                      or getattr(geometry, "grease_pencil", None) is not None):
        # A volume, or Grease Pencil drawings with their layers' own transforms, inside instances: their extent
        # cannot be read where they sit, so it is unknown, never smaller. At the top level the object's own
        # evaluated bounds hold them (``_object_box``).
        raise Unmeasurable(owner)
    cloud = geometry.instances_pointcloud()
    if cloud is None or not len(cloud.points) or depth >= DEPTH:
        return box
    picks, local = _picks(cloud), _matrices(cloud)
    order = np.argsort(picks, kind="stable")
    slots, starts = np.unique(picks[order], return_index=True)
    ends = list(starts[1:]) + [len(order)]
    references = geometry.instance_references()
    for slot, start, end in zip(slots, starts, ends):
        inner = _reference_box(references[slot], depsgraph, depth + 1, owner)
        if inner is not None:
            box = _merge(box, _moved(inner, local, order[start:end]))
    return box


def _collection_box(collection, depsgraph, depth, owner):
    """A collection as an instance draws it: each object where it is, less the collection's instance offset."""
    box = None
    offset = np.asarray(collection.instance_offset, dtype=np.float64)
    for obj in collection.all_objects:
        inner = _object_box(obj, depsgraph, depth + 1, owner)
        if inner is None:
            continue
        matrix = np.array(obj.matrix_world, dtype=np.float64)
        matrix[:3, 3] -= offset
        box = _merge(box, _moved(inner, matrix[None]))
    return box


def _reference_box(reference, depsgraph, depth, owner):
    if reference is None:
        return None   # Blender's empty instance reference draws nothing.
    if isinstance(reference, bpy.types.Object):
        return _object_box(reference.original, depsgraph, depth, owner)
    if isinstance(reference, bpy.types.Collection):
        return _collection_box(reference.original, depsgraph, depth, owner)
    if isinstance(reference, bpy.types.GeometrySet):
        return _geometry_box(reference, depsgraph, depth, owner)
    raise Unmeasurable(owner)


def _object_box(obj, depsgraph, depth, owner):
    if depth >= DEPTH:
        return None
    cache = _CACHE.get()
    key = obj.session_uid
    if cache is not None and key in cache:
        return cache[key]
    evaluated = obj.evaluated_get(depsgraph)
    box = None
    if obj.type != "EMPTY":
        try:
            geometry = bpy.types.GeometrySet.from_evaluated_object(evaluated)
        except (TypeError, RuntimeError):
            geometry = None
        if geometry is not None:
            box = _geometry_box(geometry, depsgraph, depth, owner)
        corners = np.array([tuple(c) for c in evaluated.bound_box], dtype=np.float64)
        if np.ptp(corners, axis=0).any():   # Blender's own bounds of the object's geometry (a volume among them).
            box = _merge(box, (corners.min(axis=0), corners.max(axis=0)))
    if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:
        box = _merge(box, _collection_box(obj.instance_collection, depsgraph, depth, owner))
    if cache is not None:
        cache[key] = box
    return box


def corners(obj, depsgraph=None):
    """The eight corners of the box around everything an instance of ``obj`` draws, in ``obj``'s own space; None
    when it draws nothing. Raises ``Unmeasurable`` when part of it cannot be measured."""
    depsgraph = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    box = _object_box(obj, depsgraph, 0, obj.name)
    return None if box is None else [tuple(point) for point in _box_points(*box)]


# -- area --------------------------------------------------------------------------------------------------------
def _mesh_area(mesh, matrix):
    """The area of ``mesh``'s faces after ``matrix`` (4x4), exactly, by its triangles."""
    if mesh is None or not len(mesh.polygons):
        return 0.0
    linear = np.asarray(matrix[:3, :3], dtype=np.float64)
    gram = linear.T @ linear
    s2 = float(np.trace(gram)) / 3.0
    # Rigid + uniform scale (99% of terrains): reuse Blender's C++ polygon areas directly (avoids computing
    # millions of loop_triangles and allocating float64 cross-product temporaries).
    if s2 >= 0.0 and float(np.max(np.abs(gram - s2 * np.identity(3)))) <= 1e-5 * max(1.0, s2):
        areas = np.empty(len(mesh.polygons), dtype=np.float32)
        mesh.polygons.foreach_get("area", areas)
        return float(areas.sum(dtype=np.float64) * s2)
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, co)
    co = co.reshape(-1, 3) @ linear.astype(np.float32).T
    tri = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", tri)
    idx = tri.reshape(-1, 3)
    total = 0.0
    for start in range(0, len(idx), BATCH):
        chunk = idx[start:start + BATCH]
        a = co[chunk[:, 0]]
        total += float(np.linalg.norm(np.cross(co[chunk[:, 1]] - a, co[chunk[:, 2]] - a), axis=1).sum(dtype=np.float64))
    return total * 0.5


def _stretch_area(matrices):
    """For each 4x4 matrix, the most it can grow an area: the product of its two largest singular values."""
    values = np.linalg.svd(matrices[:, :3, :3], compute_uv=False)
    return values[:, 0] * values[:, 1]


def _geometry_area(geometry, depsgraph, depth):
    """The area of what ``geometry`` draws, in its own space: its mesh exactly, and each instance as its reference's
    area grown by the most its matrix can grow one (an upper bound: exact for rotations and even scales)."""
    area = _mesh_area(getattr(geometry, "mesh", None), np.identity(4))
    cloud = geometry.instances_pointcloud()
    if cloud is None or not len(cloud.points) or depth >= DEPTH:
        return area
    picks, local = _picks(cloud), _matrices(cloud)
    references = geometry.instance_references()
    for slot in np.unique(picks):
        inner = _reference_area(references[slot], depsgraph, depth + 1)
        if inner:
            area += inner * float(_stretch_area(local[picks == slot]).sum())
    return area


def _reference_area(reference, depsgraph, depth):
    if reference is None:
        return 0.0
    if isinstance(reference, bpy.types.Object):
        return _object_area(reference.original, depsgraph, depth)
    if isinstance(reference, bpy.types.Collection):
        total = 0.0
        for obj in reference.original.all_objects:
            matrix = np.array(obj.matrix_world, dtype=np.float64)[None]
            total += _object_area(obj, depsgraph, depth + 1) * float(_stretch_area(matrix)[0])
        return total
    if isinstance(reference, bpy.types.GeometrySet):
        return _geometry_area(reference, depsgraph, depth)
    return 0.0


def _object_area(obj, depsgraph, depth):
    if depth >= DEPTH:
        return 0.0
    if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:   # Realized as its collection.
        area = _reference_area(obj.instance_collection, depsgraph, depth + 1)
        if obj.type == "EMPTY":
            return area
    elif obj.type == "EMPTY":
        return 0.0
    else:
        area = 0.0
    try:
        geometry = bpy.types.GeometrySet.from_evaluated_object(obj.evaluated_get(depsgraph))
    except (TypeError, RuntimeError):
        return area
    return area + _geometry_area(geometry, depsgraph, depth)


def surface_area(surface, space=None, depsgraph=None):
    """The area points can be scattered on: ``surface`` as evaluated now (its modifiers and the instances they make,
    realized as the scatter realizes them), measured in ``space`` (a 4x4 matrix the points are placed in; the world
    when None). Instances count by the most their transforms can grow an area, so this never undercounts."""
    depsgraph = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    matrix = np.array(surface.matrix_world, dtype=np.float64)
    if space is not None:
        matrix = np.linalg.inv(np.array(space, dtype=np.float64)) @ matrix
    try:
        geometry = bpy.types.GeometrySet.from_evaluated_object(surface.evaluated_get(depsgraph))
    except (TypeError, RuntimeError):
        return 0.0
    mesh = getattr(geometry, "mesh", None)
    area = _mesh_area(mesh, matrix)
    cloud = geometry.instances_pointcloud()
    if cloud is not None and len(cloud.points):
        picks, local = _picks(cloud), _matrices(cloud)
        references = geometry.instance_references()
        for slot in np.unique(picks):
            inner = _reference_area(references[slot], depsgraph, 1)
            if inner:
                area += inner * float(_stretch_area(matrix[None] @ local[picks == slot]).sum())
    return area


# -- render and viewport -----------------------------------------------------------------------------------------
def _twins_differ(struct):
    """Whether an RNA struct (curve data) has a setting whose render twin differs from it: every pair ``render_X``/
    ``X``, ``viewport_X``/``X`` or ``viewport_X``/``render_X`` (a curve's resolution)."""
    props = {prop.identifier for prop in struct.bl_rna.properties}
    for name in props:
        for prefix in ("render_", "viewport_"):
            if not name.startswith(prefix):
                continue
            rest = name[len(prefix):]
            for twin in (rest, "render_" + rest):
                if twin != name and twin in props and getattr(struct, twin) != getattr(struct, name):
                    return True
    return False


def render_differs(obj, scene=None, depth=0, seen=None):
    """Whether what an instance of ``obj`` draws in a render may differ from the viewport, so its viewport size
    cannot bound its render. Nothing is predicted: only an asset whose evaluation cannot depend on the mode is
    trusted, an object with no modifier active in either (Geometry Nodes, subdivision, particles, a modifier reading
    another object: each can draw differently, also through what it reads), that is not a volume or a particle or
    vertex/face instancer, whose curve data has no render twin set differently, and, for a collection instance,
    every object it instances alike. Anything else counts as differing, and renders keep its layer whole.
    ``scene`` is accepted for callers; Simplify only acts through what this rule already excludes. A chain deeper
    than ``DEPTH`` counts as differing."""
    seen = set() if seen is None else seen
    if obj is None or obj.as_pointer() in seen:
        return False
    seen.add(obj.as_pointer())
    if depth >= DEPTH or obj.type == "VOLUME" or obj.instance_type not in {"NONE", "COLLECTION"}:
        return True
    if any(mod.show_viewport or mod.show_render for mod in obj.modifiers):
        return True
    data = getattr(obj, "data", None)
    if data is not None and isinstance(data, bpy.types.Curve) and _twins_differ(data):
        return True
    if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:
        return any(render_differs(inner, scene, depth + 1, seen) for inner in obj.instance_collection.all_objects)
    return False
