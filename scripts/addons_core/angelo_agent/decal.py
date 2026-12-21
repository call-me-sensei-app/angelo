# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decal objects in Blender: placing them, conforming them to their host and keeping them conformed.

Contract: doc/angelo/decals.rst. A decal is a mesh object whose transform is its box (``decal_geometry``): moving,
turning or scaling it with Blender's own tools moves the box, and the mesh is projected again (``reproject``) from
the host's evaluated surface. The host is never changed: no modifier, no UV edit, no material slot.

What a decal's mesh carries from the host, per corner (interpolated exactly at each corner's barycentric weights):
the shading normals (as custom normals), every UV map (same names, the host's active and render ones kept active),
every colour attribute, and the material slot; plus its own UV map (``decal_material.UV_NAME``). Main thread only.
"""

import math

import bpy
import numpy as np
from mathutils import Matrix

from . import decal_collection, decal_geometry as geo, decal_images, decal_journal, decal_material, mesh_buffers
from . import decal_sources, decal_spec
from .decal_seat import _ray_to_surface, seat  # noqa: F401  (split for size: where a placement lands)
from .decal_surface import HostSurface  # noqa: F401  (split for size: a host's surface and its queries)
from .ui_text import iface_, n_

MAX_UV_MAPS = 8     # Blender's limit per mesh: a decal carries its host's maps and one of its own.
TOO_MANY_UV_MAPS = n_("{name} has {count} UV maps, the most a mesh takes: a decal needs one more of its own")
_cache = {}          # Host session_uid -> HostSurface, dropped when the host's geometry or transform changes.
# On a decal's settings: 1 when its mesh is projected from the host's faces as Blender draws them, 0 when from their
# stored order on a mirrored host (how every decal was made before 2.3.0). Unset: made before 2.3.0, decided on its
# next projection (``_project``).
AS_DRAWN = "faces_as_drawn"


_MAX_SURFACE_CACHE_ENTRIES = 8
_MAX_SURFACE_CACHE_BYTES = 256 * 1024 * 1024


def _surface_bytes(surf):
    total = 0
    for attr in ("world", "triangles", "corner_normals", "tri_vertices", "tri_loops", "tri_polygons", "tri_materials", "_local"):
        arr = getattr(surf, attr, None)
        if hasattr(arr, "nbytes"):
            total += int(arr.nbytes)
    for b in getattr(surf, "bounds", ()) or ():
        if hasattr(b, "nbytes"):
            total += int(b.nbytes)
    return total


def surface(host, depsgraph=None):
    """The host's ``HostSurface``, read again when the depsgraph watch dropped it (``decal_props._flag``: any geometry
    or transform update of the mesh, an edit that keeps its vertex count included) or when it no longer matches the
    host's name, transform or vertex count. The match is a second guard only: a same-count edit is caught by the
    watch, never by the match."""
    found = _cache.get(host.session_uid)
    if found is None or not found.matches(host):
        found = HostSurface(host, depsgraph or bpy.context.evaluated_depsgraph_get())
        _cache.pop(host.session_uid, None)
        _cache[host.session_uid] = found
        total_b = sum(_surface_bytes(s) for s in _cache.values())
        while len(_cache) > 1 and (len(_cache) > _MAX_SURFACE_CACHE_ENTRIES or total_b > _MAX_SURFACE_CACHE_BYTES):
            evicted = _cache.pop(next(iter(_cache)))
            total_b -= _surface_bytes(evicted)
    return found


def triangle_count(host, depsgraph=None):
    """The host's evaluated triangles, counted without reading its surface: the cached surface's when there is one,
    else from the evaluated mesh's faces (each n-gon is n - 2 triangles)."""
    found = _cache.get(host.session_uid)
    if found is not None and found.matches(host):
        return len(found.triangles)
    evaluated = host.evaluated_get(depsgraph or bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        sizes = np.empty(len(mesh.polygons), dtype=np.int64)
        mesh.polygons.foreach_get("loop_total", sizes)
        return int((sizes - 2).sum())
    finally:
        evaluated.to_mesh_clear()


def forget(host_uid=None):
    """Drop a host's cached surface, by its ``session_uid`` (all of them with None)."""
    if host_uid is None:
        _cache.clear()
    else:
        _cache.pop(host_uid, None)


def _reversed_corners(starts, totals):
    """Corner order with each face's corners reversed (its first kept), for faces laid out one after another."""
    within = np.arange(int(totals.sum())) - np.repeat(starts, totals)
    return np.repeat(starts, totals) + np.where(within == 0, 0, np.repeat(totals, totals) - within)


def _new_mesh_data(obj, patch, host_surface, item, drawn=True):
    mesh = obj.data
    inverse = np.linalg.inv(np.array(obj.matrix_world))
    positions = patch.positions @ inverse[:3, :3].T + inverse[:3, 3]
    corner_vertex, corner_bary = patch.corner_vertex, patch.corner_bary
    # A mirrored decal is drawn by its local winding too: each face's corners are reversed so it faces the side its
    # patch faces. A patch read from a mirrored host's stored order (``drawn`` False: a decal saved before 2.3.0)
    # keeps the corner order it was made with.
    if np.linalg.det(inverse[:3, :3]) < 0 and drawn:
        order = _reversed_corners(patch.loop_start, patch.loop_total)
        corner_vertex, corner_bary = corner_vertex[order], corner_bary[order]
    mesh.clear_geometry()
    mesh.vertices.add(len(positions))
    mesh_buffers.write_positions(mesh, positions.astype(np.float32).ravel())
    mesh.loops.add(len(corner_vertex))
    mesh.loops.foreach_set("vertex_index", corner_vertex.astype(np.int32))
    mesh.polygons.add(len(patch.loop_total))
    mesh.polygons.foreach_set("loop_start", patch.loop_start.astype(np.int32))
    if item.kind == "NORMAL" or obj.angelo_decal.finish == "HOST":
        mesh.polygons.foreach_set("material_index",
                                  host_surface.tri_materials[patch.face_triangle].astype(np.int32))
    mesh.update(calc_edges=True)
    if not len(patch.loop_total):
        return mesh
    corner_tri = np.repeat(patch.face_triangle, patch.loop_total)
    for name, active, active_render, data in host_surface.uv_maps:
        layer = mesh.uv_layers.new(name=name, do_init=False)
        values = geo.interpolate(data[host_surface.tri_loops], corner_tri, corner_bary)
        layer.data.foreach_set("uv", values.astype(np.float32).ravel())
        if active:
            mesh.uv_layers.active = layer
        if active_render:
            layer.active_render = True
    own_uv = mesh.uv_layers.new(name=decal_material.UV_NAME, do_init=False)
    own_uv.data.foreach_set("uv", patch.uv[corner_vertex].astype(np.float32).ravel())
    if not host_surface.uv_maps:
        own_uv.active_render = True
    for name, data_type, domain, data in host_surface.colours:
        attribute = mesh.color_attributes.new(name, data_type, domain)
        if domain == 'CORNER':
            values = geo.interpolate(data[host_surface.tri_loops], corner_tri, corner_bary)
        else:
            values = geo.interpolate(data[host_surface.tri_vertices], patch.vertex_triangle, patch.vertex_bary)
        attribute.data.foreach_set("color", values.astype(np.float32).ravel())
    if host_surface.active_colour and host_surface.active_colour in mesh.color_attributes:
        mesh.color_attributes.active_color_name = host_surface.active_colour
    world_normals = geo.interpolate(host_surface.corner_normals[host_surface.tri_loops], corner_tri,
                                    corner_bary)
    local_normals = world_normals @ np.array(obj.matrix_world)[:3, :3]   # Inverse transpose of the inverse.
    local_normals /= np.maximum(np.linalg.norm(local_normals, axis=1, keepdims=True), 1e-30)
    mesh.normals_split_custom_set(local_normals.tolist())
    return mesh


def _painted(material):
    """Whether ``material`` samples a relief or normal map Angelo derived that the person then painted on."""
    node = decal_material.decal_texture(material) if material is not None else None
    image = node.image if node is not None else None
    return image is not None and bool(image.get(decal_images.DERIVED)) and not decal_images._as_made(image)


def _wanted_materials(obj, host, item):
    """The materials ``obj`` draws with (resolved, made when missing; may refuse): nothing of ``obj`` changes."""
    settings = obj.angelo_decal
    if item.image and obj.material_slots and all(_painted(slot.material) for slot in obj.material_slots):
        return [slot.material for slot in obj.material_slots]   # Its painted relief stays (a refit, a rebuild).
    if item.kind == "MATERIAL":
        return [decal_material.masked(item, decal_material.source_of(obj))]
    if item.kind == "IMAGE" and settings.finish == "OWN":
        return [decal_material.own(item)]
    slots = [slot.material for slot in host.material_slots] or [None]
    return [decal_material.on_host(item, host, material, settings.finish) for material in slots]


def _assign_materials(obj, wanted):
    mesh = obj.data
    if [m for m in mesh.materials] != wanted:
        mesh.materials.clear()
        for material in wanted:
            mesh.materials.append(material)


DEFORMERS = frozenset({"ARMATURE", "LATTICE", "MESH_DEFORM", "SURFACE_DEFORM", "HOOK", "CURVE", "CAST", "WAVE",
                       "SIMPLE_DEFORM", "LAPLACIANDEFORM", "WARP", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "NODES"})
DEFORM_NAME = "Angelo Decal Deform"


def deforming(host):
    """Whether ``host``'s surface can change from frame to frame: shape keys, or a modifier that moves vertices
    over time (an armature, a lattice, a cache, Geometry Nodes...)."""
    return bool(getattr(host.data, "shape_keys", None)) or any(m.type in DEFORMERS for m in host.modifiers)


def _follow_deformation(obj, host):
    """On a deforming host, a Surface Deform modifier bound to it at this frame carries the decal through every
    other frame (and every render) with the host; elsewhere the decal has none."""
    modifier = obj.modifiers.get(DEFORM_NAME)
    if not deforming(host) or not len(obj.data.polygons):
        if modifier is not None:
            obj.modifiers.remove(modifier)
        return
    if modifier is None:
        modifier = obj.modifiers.new(DEFORM_NAME, 'SURFACE_DEFORM')
        modifier.falloff = 4.0
    modifier.target = host
    with bpy.context.temp_override(object=obj, active_object=obj):
        if modifier.is_bound:
            bpy.ops.object.surfacedeform_bind(modifier=modifier.name)   # Unbind the old mesh...
        bpy.ops.object.surfacedeform_bind(modifier=modifier.name)       # ...and bind the new one, here.


def _collapsed(matrix):
    """Whether a transform squashes space flat: its axes' volume against their lengths (a tiny uniform scale is not)."""
    length = np.linalg.norm(matrix[:3, :3], axis=0)
    return bool(length.min() <= 0.0) or abs(np.linalg.det(matrix[:3, :3])) < 1e-9 * float(np.prod(length))


def _project(settings, host_surface, box):
    """``(patch, drawn, stamp)``: the patch under ``box``, whether it was read from the host's faces as drawn, and the
    ``AS_DRAWN`` choice to record (None: nothing to record). A decal from before 2.3.0 on a mirrored host keeps the
    stored order only where the faces as drawn give it nothing and the stored order does (the side it was made on).
    The choice is made, and recorded, only on a mirrored host: on an unmirrored one both orders are the same, so a
    recorded choice stays for when the host is mirrored again."""
    def project(triangles):
        return geo.project(triangles, box, settings.offset, math.radians(settings.angle), bounds=host_surface.bounds)
    stamp = settings.get(AS_DRAWN)
    if not host_surface.mirrored or stamp == 1:
        return project(host_surface.triangles), True, None
    patch = project(host_surface.triangles) if stamp is None else None
    if patch is not None and not patch.empty:
        return patch, True, 1
    stored = project(host_surface.triangles[:, [0, 2, 1]])
    stored.corner_bary, stored.vertex_bary = stored.corner_bary[:, [0, 2, 1]], stored.vertex_bary[:, [0, 2, 1]]
    if stamp == 0:
        return stored, False, None
    if not stored.empty:
        return stored, False, 0
    return patch, True, None


def stored_side(obj, host_surface):
    """Whether ``obj``'s mesh was read from its mirrored host's stored order (it then sits on that order's side): its
    recorded choice; a decal with none is from before 2.3.0, which always read the stored order, and its mesh stays
    as that read it until it is projected again (which records a choice). Never what a projection now would pick."""
    if not host_surface.mirrored:
        return False
    return obj.angelo_decal.get(AS_DRAWN) != 1


def read_triangles(obj, host_surface):
    """The host's world triangles ``obj``'s patch comes from, in the order it was read by (``stored_side``): the ones
    its box's projection keeps faces of after clipping (``decal_geometry.project``'s ``face_triangle``), (K, 3, 3)."""
    triangles = host_surface.triangles[:, [0, 2, 1]] if stored_side(obj, host_surface) else host_surface.triangles
    settings = obj.angelo_decal
    patch = geo.project(triangles, np.array(obj.matrix_world), settings.offset, math.radians(settings.angle),
                        bounds=host_surface.bounds)
    if patch.empty:
        return triangles[:0]
    return triangles[np.unique(patch.face_triangle)]


def reproject(obj, depsgraph=None, miss=None):
    """Project ``obj``'s box onto its host again; returns the patch (``miss``: the refusal text if it has no faces)."""
    settings, item = obj.angelo_decal, decal_images.item_of(obj)
    if (host := settings.host) is None or item is None or host.type != 'MESH':
        return None
    from .decal_props import editable
    if not editable(obj):   # Linked from a library: its file's mesh stands.
        return None
    box, held, above = np.array(obj.matrix_world), np.array(host.matrix_world), host
    while above is not None and above != obj:   # A host parented under the decal: a parent cycle.
        above = above.parent
    if obj.mode != 'OBJECT' or _collapsed(box) or _collapsed(held) or above is obj:
        raise decal_spec.Refused("%s is in Edit Mode, scaled flat, or above its host" % obj.name)
    host_surface = surface(host, depsgraph)
    patch, drawn, stamp = _project(settings, host_surface, box)
    if miss is not None and not len(patch.loop_start):   # Every refusal comes before any write (a miss: no material).
        raise decal_spec.Refused("%s finds no surface where it is" % obj.name, miss)
    if len(host_surface.uv_maps) >= MAX_UV_MAPS and len(patch.loop_start):   # Its own map would be one too many.
        raise decal_spec.Refused("%s has %d UV maps; a decal needs one more of its own" % (host.name, MAX_UV_MAPS),
                                 iface_(TOO_MANY_UV_MAPS, name=host.name, count=MAX_UV_MAPS))
    wanted = _wanted_materials(obj, host, item) if len(patch.loop_start) else None
    try:
        inverse = host.matrix_world.inverted() if obj.parent != host else None
    except ValueError as error:   # Single precision can fail where the check above did not.
        raise decal_spec.Refused("%s's transform has no inverse" % host.name) from error
    if inverse is not None:   # Moved to another host: it follows that one now, where it is.
        world = obj.matrix_world.copy()
        obj.parent, obj.matrix_parent_inverse = host, inverse
        obj.matrix_world = world
    if obj.data.users > 1:   # A duplicate sharing its mesh (Alt+D): this decal gets its own (journalled).
        decal_journal.own_mesh(obj)
    if wanted is not None:
        _assign_materials(obj, wanted)   # First: changing slots renumbers the faces' material indices.
    if stamp is not None:
        settings[AS_DRAWN] = stamp
    _new_mesh_data(obj, patch, host_surface, item, drawn)
    _follow_deformation(obj, host)
    settings.coverage = patch.coverage
    return patch


def _overlapping_layer(host, matrix, exclude=()):
    """1 + the highest layer of the host's decals whose boxes overlap this one, or 0."""
    center = np.array(matrix)[:3, 3]
    reach = np.linalg.norm(np.array(matrix)[:3, :3], axis=0)[:2].sum() / 2
    layer = -1
    for other in bpy.data.objects:
        settings = getattr(other, "angelo_decal", None)
        if other in exclude or settings is None or not settings.is_decal or settings.host != host:
            continue
        other_matrix = np.array(other.matrix_world)
        other_reach = np.linalg.norm(other_matrix[:3, :3], axis=0)[:2].sum() / 2
        if np.linalg.norm(other_matrix[:3, 3] - center) < reach + other_reach:
            layer = max(layer, settings.layer)
    return layer + 1


def make(host, item, matrix, spec, name=None):
    """One decal object on ``host`` with box ``matrix`` (4x4 numpy), conformed, layered and parented."""
    host_surface = surface(host)
    size = np.linalg.norm(matrix[:3, :3], axis=0)
    mesh = bpy.data.meshes.new("Decal " + item.id)
    title = item.title if item.image else item.id.replace("_", " ").title()
    obj = bpy.data.objects.new(name or ("Decal " + title), mesh)
    decal_collection.where(host).objects.link(obj)
    obj.matrix_world = Matrix(matrix.tolist())
    obj.parent = host
    obj.matrix_parent_inverse = host.matrix_world.inverted()
    obj.visible_shadow = False
    settings = obj.angelo_decal
    settings.item = item.id
    if item.image:   # A picture: by pointer (bound by its identity now), so a renamed image stays its source.
        settings.image = decal_images.image_of(item)
        settings.use, settings.mask = item.use, item.mask
    settings.is_decal, settings.host = True, host
    settings.finish = spec.get("finish") or item.finish
    settings.material = spec.get("material", "") or ""
    settings.opacity = spec.get("opacity", 1.0)
    settings.angle = spec.get("angle", 80.0)
    settings.layer = _overlapping_layer(host, matrix, exclude=(obj,))
    settings.offset = geo.default_offset(size, host_surface.diagonal) * (1 + settings.layer)
    settings[AS_DRAWN] = 1
    reproject(obj)
    return obj


def _layout(spec, diagonal):
    """(item, (width, height), (u, v) offset) of each decal a validated ``spec`` makes: copies of one item, or a set
    of pictures in reading order at one pixel density (``decal_sources``), each fitted into ``size`` when given."""
    items = spec["items"]
    if len(items) == 1:
        item = items[0]
        size = spec["size"] or decal_spec.default_size(item, diagonal, spec["density"])
        _sizes_ok([size])
        return [(item, tuple(size), offset) for offset in decal_spec.copy_offsets(spec, size)]
    if spec["size"]:
        sizes = [decal_sources.fit((each.aspect, 1.0), spec["size"]) for each in items]
    else:
        sizes = decal_sources.natural_sizes([each.pixels for each in items], diagonal, spec["density"])
    offsets = decal_sources.set_offsets(sizes, spec["rows"], (0.0, 0.0), spec["spacing"])
    if not spec["size"] and not spec["density"] and not any(spec["spacing"]):   # A default set fits its host.
        sizes, offsets = decal_sources.fit_set(sizes, offsets, diagonal)
    _sizes_ok(sizes)
    ou, ov = spec["offset"]
    return [(item, size, (u + ou, v + ov)) for item, size, (u, v) in zip(items, sizes, offsets)]


def _sizes_ok(sizes):
    for width, height in sizes:
        if not (1e-5 <= width <= decal_spec.MAX_SIZE and 1e-5 <= height <= decal_spec.MAX_SIZE):
            raise decal_spec.Refused("a decal %.3g x %.3g m is outside 1e-5 to %g m; give size or density"
                                     % (width, height, decal_spec.MAX_SIZE))


def place(host, spec):
    """Every decal a validated ``spec`` asks for on ``host``: [(object or None, reason)] per copy, in order."""
    host_surface = surface(host)
    if not len(host_surface.triangles):
        raise decal_spec.Refused("%s has no faces to put a decal on" % host.name)
    seated = seat(host_surface, spec)
    if seated is None:
        raise decal_spec.Refused("nothing of %s is seen from that direction" % host.name)
    point, normal = seated
    base = geo.frame(point, normal, angle=spec["rotation"])
    made = []
    for item, (width, height), (ou, ov) in _layout(spec, host_surface.diagonal):
        depth = spec["depth"] or max(width, height) * 0.5
        guess = point + base[:, 0] * ou + base[:, 1] * ov
        found = _ray_to_surface(host_surface, guess + normal * max(depth, host_surface.diagonal * 0.05), -normal)
        if found is None:
            made.append((None, "no surface under the copy at offset (%.4g, %.4g)" % (ou, ov)))
            continue
        hit, hit_normal = found
        rotation = geo.frame(hit, hit_normal, angle=spec["rotation"])
        obj = make(host, item, geo.box_matrix(hit, rotation, (width, height, depth)), spec)
        if not discard_empty(obj):
            made.append((obj, ""))
        else:   # The surface there faces away from the decal (the back of a single-sided plane): a miss.
            made.append((None, "no surface faces the copy at offset (%.4g, %.4g)" % (ou, ov)))
    return made


def discard_empty(obj):
    """Remove a decal no face of its host was projected onto (with its own mesh); whether it was removed."""
    if len(obj.data.polygons):
        return False
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)
    return True


def decals_of(host):
    return [obj for obj in bpy.data.objects
            if getattr(obj, "angelo_decal", None) is not None and obj.angelo_decal.is_decal
            and obj.angelo_decal.host == host]
