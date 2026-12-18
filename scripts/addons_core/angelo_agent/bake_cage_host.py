# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A high-to-low bake's measured distances (``bake_cage``) on Blender's main thread.

The target and the sources are read as the view layer evaluates them (the evaluated mesh, every modifier enabled
for the viewport, and the evaluated object's own world matrix) and the sources become one BVH (``mathutils.bvhtree``), which ``hits`` walks: each ray is cast again from just
past its last hit until it leaves the reach (outward: the end of the sources), so every surface on the way is
counted (overlapping parts included).
Nothing in the scene is written. A job's admission runs twice (its approval, then its start), so the last result is
kept under a digest of the very arrays it measured: the same geometry is measured once, and any change measures again.

Contract: doc/angelo/long_jobs.rst, "High to low".
"""

import collections
import hashlib

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import bake_cage, mesh_buffers

MAX_HITS = 256      # Surfaces one ray's walk counts; a 257th within its reach leaves it unfinished: nothing is measured.
# How far past a hit the next cast starts, as a share of the hit's own coordinates (the precision Blender's
# single-precision BVH has there; never the scene's size, which a far-off source would inflate past a thin part's
# thickness), with a thousandth of the scene's diagonal as the least, for a hit at the origin. Two crossings closer
# than that count as one (doc/angelo/long_jobs.rst, "Limits").
STEP = 4e-6
# A hit this share of its cast's coordinates (start and hit) past the reach counts as at it (single precision is about
# an eighth of this): the BVH's own rounding of a distance never drops a hit at the reach.
PRECISION = 1e-6
# Measured distances by the digest of the arrays measured, newest last. One job measures each of its pairs at its
# approval and again at its start, so the cache holds as many geometries as a job may pair (bake_maps_spec.MAX_PAIRS):
# kept to the last one, the second pair evicted the first and every pair was measured twice.
_measured = collections.OrderedDict()
KEPT = 16   # bake_maps_spec.MAX_PAIRS (pure, so not imported here)
# The same results by the target's own digest and its sources' names: each bake step makes its cage from these, reading
# only the target (a low-poly mesh), never its sources again (2.2.0 bake review, S6: a 2M-triangle source was read and
# hashed for every step, up to about 128 times a job). The sources are as measured at the job's start (its admission
# measures them again then), so an edit to a source during the job does not move the cage.
_by_target = collections.OrderedDict()


def _world(obj, depsgraph, normals=False):
    """The object's evaluated triangles in world space: (positions (V, 3) float64, tris (T, 3) int32), and with
    ``normals`` its averaged vertex normals in world space (the direction Blender's cage rays take) and each
    triangle's polygon normal in world space (what Blender pushes a flat polygon along). The world matrix is the
    evaluated object's (the depsgraph's own frame and scene), never the original ID's."""
    owner = obj.evaluated_get(depsgraph)
    mesh = owner.to_mesh()
    try:
        mesh.calc_loop_triangles()
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        positions = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, positions)
        if normals:
            local_normals = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertex_normals.foreach_get("vector", local_normals)
            polygons = np.empty(len(mesh.loop_triangles), dtype=np.int64)
            mesh.loop_triangles.foreach_get("polygon_index", polygons)
            polygon_normals = np.empty(len(mesh.polygons) * 3, dtype=np.float32)
            mesh.polygons.foreach_get("normal", polygon_normals)
            polygon_normals = polygon_normals.reshape(-1, 3)[polygons]
    finally:
        owner.to_mesh_clear()
    m = np.asarray(owner.matrix_world, dtype=np.float64)
    world = positions.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]
    tris = tris.reshape(-1, 3)
    if np.linalg.det(m[:3, :3]) < 0:   # Blender draws a mirrored object by its own winding: faces as drawn.
        tris = np.ascontiguousarray(tris[:, [0, 2, 1]])
    if not normals:
        return world, tris
    inverse = np.linalg.inv(m[:3, :3])   # Only after the similarity gate (``measure``): never singular here.

    def shown(local):   # Inverse transpose, unit.
        turned = local.reshape(-1, 3).astype(np.float64) @ inverse
        length = np.linalg.norm(turned, axis=1)
        return turned / np.where(length > 0.0, length, 1.0)[:, None]
    return world, tris, shown(local_normals), shown(polygon_normals)


def _basis(obj, depsgraph):
    """The evaluated object's 3x3 world matrix (the depsgraph's frame and scene)."""
    return np.ascontiguousarray(np.asarray(obj.evaluated_get(depsgraph).matrix_world, dtype=np.float64)[:3, :3])


def _caster(tree, extent, pieces, touched=None):
    """``bake_cage``'s ``hits`` over ``tree``. ``reach=None`` walks to the end of the sources (until the BVH meets
    nothing more, or the cap). ``pieces``: per triangle of the tree, its closed piece (``bake_cage.crossing_pieces``;
    None for an open piece). ``extent``: the diagonal of a box holding the target and every source, for the least step.
    ``touched``: a set each counted hit's triangle is added to (the triangles the measurement depends on).

    Each cast starts on the original ray (placed in double precision, never from the single-precision hit before it,
    which would drift sideways), and each hit's distance is that start's own distance along the ray plus the distance
    Blender measured to it (never its rounded position, nor a sum of steps). With a reach, a hit counts when its
    distance is within ``PRECISION`` of its own cast's coordinates (start and hit, never the scene's size) past the
    reach; the BVH is asked for more than that, rounded up to single precision, so its strict ``<`` never drops a hit
    that counts, and the walk ends where its next start, as rounded, is past the reach by more than that."""
    least = 1e-3 * extent
    ray_cast = tree.ray_cast
    inf32 = np.float32(np.inf)
    _f32 = np.float32
    _nextafter = np.nextafter
    _Vector = Vector
    touched_add = touched.add if touched is not None else None

    def hits(origin, direction, reach):
        out = []
        ox, oy, oz = float(origin[0]), float(origin[1]), float(origin[2])
        wx, wy, wz = float(direction[0]), float(direction[1]), float(direction[2])
        way, base = _Vector((wx, wy, wz)), 0.0
        while True:
            # Single precision: its own distance along the ray is where it starts.
            start = _Vector((ox + wx * base, oy + wy * base, oz + wz * base))
            px, py, pz = start
            at = (px - ox) * wx + (py - oy) * wy + (pz - oz) * wz
            if reach is None:
                location, _normal, index, distance = ray_cast(start, way)
            else:
                near = max(abs(px), abs(py), abs(pz))
                if at > reach + PRECISION * near:
                    break
                left = reach - at
                if left < 0.0:
                    left = 0.0
                asked = float(_nextafter(_f32(left + 2.0 * PRECISION * (near + left)), inf32))
                location, _normal, index, distance = ray_cast(start, way, asked)
            if location is None:
                break
            along = at + float(distance)
            if reach is not None:
                lx, ly, lz = location
                if along > reach + PRECISION * max(near, abs(lx), abs(ly), abs(lz)):
                    break   # Past the reach: not on this walk.
            if len(out) == MAX_HITS:   # A crossing past the cap, within the reach: the walk can't be finished.
                raise bake_cage.TooManyCrossings()
            out.append((along, pieces[index]))
            if touched_add is not None:
                touched_add(index)
            hx, hy, hz = ox + wx * along, oy + wy * along, oz + wz * along
            base = along + STEP * max(max(abs(hx), abs(hy), abs(hz)), least, 1e-30)
        return out
    return hits


def _step(point, least):
    """How far past a hit the next cast starts: ``STEP`` of the point's largest coordinate (the precision Blender's
    single-precision BVH has there), never less than ``least``."""
    return STEP * max(float(np.abs(np.asarray(point, dtype=np.float64)).max()), least, 1e-30)


def target_scale(depsgraph, target):
    """The target's uniform scale as ``depsgraph`` evaluates it (``bake_cage.uniform_scale``); None when it is none."""
    return bake_cage.uniform_scale(_basis(target, depsgraph))


class Changed(Exception):
    """A bake's target is no longer as its distances were measured: another scale (or none), or no automatic cage."""


def bake_cage_for(depsgraph, target, sources, measured, scale, *, scene=None, records=None):
    """For a bake admitted with the distances ``measured`` at the target's uniform ``scale``, as it bakes: the
    automatic cage to bake with (``_make_cage``), None when none was planned. ``Changed`` when the target is no longer
    as measured: another scale (checked first, before its mesh is read: an animated scale or a driver between a job's
    steps; a non-uniform one has no extrusion), or another measurement where it is now (moved, reshaped: its
    extrusion, ray distance and cage were measured for where it was, so the cage and the ray distance the bake is
    given stay one measurement's), or a planned cage that can't be made."""
    now = target_scale(depsgraph, target)
    if now is None or scale is None or abs(now - scale) > bake_cage.SIMILAR * scale:
        raise Changed()
    found = _for_step(depsgraph, target, sources)   # The admitted one when the target reads the same (its digest).
    if dict(found[0]) != measured:
        raise Changed()
    if "cage" not in measured:
        return None
    cage = _make_cage(depsgraph, target, found, scene=scene, records=records)
    if cage is None:
        raise Changed()
    return cage


def measure(depsgraph, target, sources):
    """``bake_cage.separation`` for baking ``sources`` onto ``target``, read from ``depsgraph``, with the automatic
    cage's facts (``cage``) when one reaches points the single extrusion leaves out. A target whose evaluated matrix is
    no similarity (``bake_cage.uniform_scale``: non-uniform, sheared or collapsed) is refused before any mesh is read."""
    if target_scale(depsgraph, target) is None:
        return {"refused": bake_cage.NON_UNIFORM}
    return dict(_measure(depsgraph, target, sources)[0])


def _target_key(target, target_arrays, target_normals, target_faces, basis, sources):
    digest = hashlib.blake2b(digest_size=16)
    for array in (*target_arrays, target_normals, target_faces, basis):
        digest.update(array.tobytes())
    return digest.hexdigest(), tuple(source.name for source in sources)


def _measure(depsgraph, target, sources):
    """``(result, offsets, normals)``, measured once per geometry (``_measured``)."""
    *target_arrays, target_normals, target_faces = _world(target, depsgraph, normals=True)
    basis = _basis(target, depsgraph)
    source_arrays = [_world(source, depsgraph) for source in sources]
    digest = hashlib.blake2b(digest_size=16)
    for positions, tris in [target_arrays, *source_arrays]:
        digest.update(positions.tobytes())
        digest.update(tris.tobytes())
        digest.update(b"|")
    digest.update(target_normals.tobytes())
    digest.update(target_faces.tobytes())
    digest.update(basis.tobytes())   # The extrusion is in the target's units.
    key = digest.hexdigest()
    by_target = _target_key(target, target_arrays, target_normals, target_faces, basis, sources)
    if key in _measured:
        _measured.move_to_end(key)
        _remember(by_target, _measured[key])
        return _measured[key]
    offset, positions, tris = 0, [], []
    for source_positions, source_tris in source_arrays:
        positions.append(source_positions)
        tris.append(source_tris + offset)
        offset += len(source_positions)
    every = np.concatenate([target_arrays[0], *positions])
    extent = float(np.linalg.norm(every.max(axis=0) - every.min(axis=0))) if len(every) else 0.0
    every_tri = np.concatenate(tris)
    tree = BVHTree.FromPolygons(np.concatenate(positions).tolist(), every_tri.tolist(), all_triangles=True)
    from .game_ready_metrics import Geometry   # Loaded with the first bake that measures (nothing at load).
    touched = set()   # The source triangles any measuring ray met.
    caster = _caster(tree, extent, bake_cage.crossing_pieces(source_arrays), touched)   # Each source alone.
    result = bake_cage.separation(Geometry(*target_arrays), caster, basis=basis, faces=target_faces)
    offsets = None
    if result.get("missed_share", 0.0) > 0.0:   # One extrusion leaves points out: a per-vertex cage may reach them.
        world_push = result["extrusion"] * bake_cage.uniform_scale(basis)
        offsets, cage = bake_cage.vertex_cage(Geometry(*target_arrays), target_normals, caster, faces=target_faces,
                                              single=(world_push, result["ray_distance"]))
        if cage.get("refused"):   # A walk past the cap: nothing is measured (the refusal goes to the request).
            result, offsets = {"refused": cage["refused"]}, None
        elif offsets is not None:   # Fewer misses than the single extrusion over the same points.
            result["cage"] = cage
    if "extrusion" in result:   # Distances single precision can't resolve where the scene lies: refused.
        scale = bake_cage.uniform_scale(basis)
        sizes = [result["extrusion"] * scale, result["ray_distance"]]
        if "cage" in result:   # The offsets the cage is made with, never the rounded one its facts show.
            sizes += [result["cage"]["ray_distance"], float(np.max(offsets))]
        # The precision where the measured distances came from: the bake's ray origins (the target's surface pushed
        # out, as far as the largest distance checked) and every source triangle a measuring ray met (a hit near the
        # origin on a triangle whose corners lie far out is no finer than those corners). A source no ray meets,
        # however far off, never counts.
        target_positions = target_arrays[0]
        largest = float(np.abs(target_positions).max()) + max(sizes) if len(target_positions) else 0.0
        if touched:
            met = every[len(target_positions):][every_tri[sorted(touched)].reshape(-1)]   # The sources' slice.
            largest = max(largest, float(np.abs(met).max()))
        if bake_cage.below_resolution(sizes, largest):
            result, offsets = {"refused": bake_cage.BELOW_RESOLUTION}, None
    _measured[key] = (result, offsets, target_normals)
    while len(_measured) > KEPT:
        _measured.popitem(last=False)
    _remember(by_target, _measured[key])
    return _measured[key]


def _remember(key, measured):
    _by_target[key] = measured
    _by_target.move_to_end(key)
    while len(_by_target) > KEPT:
        _by_target.popitem(last=False)


def _for_step(depsgraph, target, sources):
    """A step's measured distances: the target read again (its digest, cheap), its sources' as last measured; a target
    never measured (or changed since) is measured in full. A target no longer a similarity: ``{"refused": ...}``, its
    mesh never read (its matrix can't be inverted when collapsed)."""
    if target_scale(depsgraph, target) is None:
        return {"refused": bake_cage.NON_UNIFORM}, None, None
    *target_arrays, target_normals, target_faces = _world(target, depsgraph, normals=True)
    found = _by_target.get(_target_key(target, target_arrays, target_normals, target_faces, _basis(target, depsgraph),
                                       sources))
    return found if found is not None else _measure(depsgraph, target, sources)


CAGE_NAME = "Angelo Bake Cage"


def make_cage(depsgraph, target, sources, *, scene=None, records=None):
    """Build the automatic cage ``_for_step`` chose for ``target`` and hand its ownership to ``records`` if given."""
    return _make_cage(depsgraph, target, _for_step(depsgraph, target, sources), scene=scene, records=records)


def _make_cage(depsgraph, target, found, *, scene=None, records=None):
    """The automatic cage of the measurement ``found`` (``_for_step``'s) for baking onto ``target``
    (doc/angelo/long_jobs.rst, "Automatic cage") as a temporary object: a copy of the target's evaluated mesh (so its
    faces match the bake's), each vertex moved out along its averaged normal by its offset, at the target's evaluated
    transform, hidden. None when the measurement chose no cage. The caller owns it via ``records``, if supplied."""
    result, offsets, normals = found
    if "cage" not in result or offsets is None:
        return None
    import bpy
    mesh = bpy.data.meshes.new_from_object(target.evaluated_get(depsgraph), preserve_all_data_layers=False,
                                           depsgraph=depsgraph)
    cage = record = None
    try:
        mesh.name = CAGE_NAME
        placed = target.evaluated_get(depsgraph).matrix_world   # The frame and scene the step bakes, as measured.
        m = np.asarray(placed, dtype=np.float64)
        local = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, local)
        moved = local.reshape(-1, 3).astype(np.float64) + (offsets[:, None] * normals) @ np.linalg.inv(m[:3, :3]).T
        mesh_buffers.write_positions(mesh, moved.astype(np.float32).ravel())
        mesh.update()
        cage = bpy.data.objects.new(CAGE_NAME, mesh)
        cage.matrix_world = placed.copy()
        cage.hide_render, cage.hide_select, cage.display_type = True, True, 'WIRE'
        # The bake's graph must evaluate the cage mesh even though the cage stays out of rendered pictures.
        _home(target, bpy.context).objects.link(cage)
        if records is not None:
            from . import bake_maps_held
            record = bake_maps_held.cage_record(cage, scene)
            records.append(record)
    except BaseException:
        if record is not None:
            bake_maps_held.remove_cage(record, scene, recover=False)
        else:
            if cage is not None:
                bpy.data.objects.remove(cage)
            bpy.data.meshes.remove(mesh)
        raise
    return cage


def _home(target, context):
    """The collection a cage for ``target`` goes in: one of the target's that is this file's own (not linked from a
    library or an override, which can't take a new object), held by no other scene and included in the view layer;
    else the scene's own collection, which every view layer evaluates."""
    included = set()
    stack = [context.view_layer.layer_collection]
    while stack:
        layer = stack.pop()
        if not layer.exclude:
            included.add(layer.collection.session_uid)
            stack.extend(layer.children)
    # Only a collection no other scene holds (scene_homes; W-20 r2 MUST-1): never one a Linked Copy scene shares.
    from . import scene_homes
    return scene_homes.home(context.scene, target.users_collection,
                            usable=lambda collection: collection.session_uid in included)
