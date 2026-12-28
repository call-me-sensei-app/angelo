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

from . import (decal_cache, decal_collection, decal_geometry as geo, decal_images, decal_journal, decal_material,
               decal_material_controls as controls_mod, decal_sources, decal_spec, mesh_buffers)
from .decal_cache import (  # noqa: F401  Split for 500-line budget; re-exported for callers.
    DEFORMERS,
    DEFORM_NAME,
    _cache,
    _chart_cache,
    _geom_state,
    _last_patch_tris,
    _put_bounded,
    _surface_bytes,
    _unfold_reports,
    deforming,
    follow_deformation as _follow_deformation,
    forget,
    last_unfold_report,
    prune_dead_caches,
    surface,
    sync_weathering_attrs as _sync_weathering_attrs,
    write_fade_attr as _write_fade_attr,
)
from .decal_seat import _ray_to_surface, seat  # noqa: F401  (split for size: where a placement lands)
from .decal_surface import HostSurface  # noqa: F401  (split for size: a host's surface and its queries)
from .ui_text import iface_, n_

MAX_UV_MAPS = 8     # Blender's limit per mesh: a decal carries its host's maps and one of its own.
TOO_MANY_UV_MAPS = n_("{name} has {count} UV maps, the most a mesh takes: a decal needs one more of its own")
# On a decal's settings: 1 when its mesh is projected from the host's faces as Blender draws them, 0 when from their
# stored order on a mirrored host (how every decal was made before 2.3.0). Unset: made before 2.3.0, decided on its
# next projection (``_project``).
AS_DRAWN = "faces_as_drawn"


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
    uv_vals = patch.corner_uv if patch.corner_uv is not None else patch.uv[corner_vertex]
    if np.linalg.det(inverse[:3, :3]) < 0 and drawn and patch.corner_uv is not None:
        uv_vals = patch.corner_uv[order]
    own_uv.data.foreach_set("uv", uv_vals.astype(np.float32).ravel())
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
    _sync_weathering_attrs(mesh, host_surface, patch.vertex_triangle, patch.vertex_bary)
    world_normals = geo.interpolate(host_surface.corner_normals[host_surface.tri_loops], corner_tri,
                                    corner_bary)
    _write_fade_attr(mesh, obj, world_normals)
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
    controls = controls_mod.wanted(settings, item, obj)
    if item.kind == "MATERIAL":
        return [decal_material.masked(item, decal_material.source_of(obj), controls=controls)]
    if item.kind == "IMAGE" and settings.finish == "OWN":
        return [decal_material.own(item, controls=controls)]
    slots = [slot.material for slot in host.material_slots] or [None]
    return [decal_material.on_host(item, host, material, settings.finish, controls=controls) for material in slots]


def _assign_materials(obj, wanted):
    mesh = obj.data
    if [m for m in mesh.materials] != wanted:
        mesh.materials.clear()
        for material in wanted:
            mesh.materials.append(material)


def _collapsed(matrix):
    """Whether a transform squashes space flat: its axes' volume against their lengths (a tiny uniform scale is not)."""
    length = np.linalg.norm(matrix[:3, :3], axis=0)
    return bool(length.min() <= 0.0) or abs(np.linalg.det(matrix[:3, :3])) < 1e-9 * float(np.prod(length))


def _project(settings, host_surface, box, decal_uid=None):
    """``(patch, drawn, stamp)``: the patch under ``box``, whether it was read from the host's faces as drawn, and the
    ``AS_DRAWN`` choice to record (None: nothing to record). A decal from before 2.3.0 on a mirrored host keeps the
    stored order only where the faces as drawn give it nothing and the stored order does (the side it was made on).
    The choice is made, and recorded, only on a mirrored host: on an unmirrored one both orders are the same, so a
    recorded choice stays for when the host is mirrored again."""
    projection = str(getattr(settings, "projection", "PLANAR") or "PLANAR").upper()
    angle_deg = min(float(settings.angle), 89.9) if projection == "PLANAR" else min(float(settings.angle), 180.0)
    crease_rad = math.radians(float(getattr(settings, "crease", 75.0)))

    def project(triangles, use_host_adj=True):
        if projection == "CONFORM":
            from . import decal_unfold
            adj = host_surface.adjacency_for_box(box) if use_host_adj else None
            sig = (round(angle_deg, 3), round(crease_rad, 4), use_host_adj)
            h_uid = getattr(host_surface, "host_uid", id(host_surface))
            cached = _chart_cache.get(decal_uid) if decal_uid is not None else None
            chart = cached[3] if (cached is not None and cached[0] == h_uid
                                  and cached[1] == host_surface.geom_digest and cached[2] == sig) else None
            fresh = False
            if chart is None and decal_uid is not None:
                # Single unfold with CACHE_MARGIN on cache miss (avoids double-unfolding).
                built = decal_unfold.unfold_chart(
                    triangles, box, max_angle=math.radians(angle_deg), crease_angle=crease_rad,
                    margin=decal_unfold.CACHE_MARGIN, adjacency=adj,
                    tri_vertices=host_surface.tri_vertices if use_host_adj else None,
                    bounds=host_surface.bounds if use_host_adj else None,
                )
                if built is not None and len(built.tri_indices) > 0:
                    _put_bounded(_chart_cache, decal_uid, (h_uid, host_surface.geom_digest, sig, built))
                    chart = built
                    fresh = True
            patch = geo.project(
                triangles, box, settings.offset, math.radians(angle_deg),
                bounds=host_surface.bounds if use_host_adj else None,
                projection="CONFORM", crease_angle=crease_rad, adjacency=adj,
                tri_vertices=host_surface.tri_vertices if use_host_adj else None,
                chart=chart, chart_exact=fresh,
            )
            # If an out-of-margin drag forced a fresh unfold, update the cache so subsequent ticks hit!
            if decal_uid is not None and patch.built_chart is not None and patch.built_chart is not chart:
                _put_bounded(_chart_cache, decal_uid, (h_uid, host_surface.geom_digest, sig, patch.built_chart))
            if decal_uid is not None and patch.unfold_report is not None:
                _put_bounded(_unfold_reports, decal_uid, dict(patch.unfold_report))
            return patch
        return geo.project(triangles, box, settings.offset, math.radians(angle_deg), bounds=host_surface.bounds)
    stamp = settings.get(AS_DRAWN)
    if not host_surface.mirrored or stamp == 1:
        return project(host_surface.triangles, True), True, None
    patch = project(host_surface.triangles, True) if stamp is None else None
    if patch is not None and not patch.empty:
        return patch, True, 1
    stored = project(host_surface.triangles[:, [0, 2, 1]], False)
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


def read_triangles(obj, host_surface, patch=None):
    """The host's world triangles ``obj``'s patch comes from, in the order it was read by (``stored_side``): the ones
    its box's projection keeps faces of after clipping (``decal_geometry.project``'s ``face_triangle``), (K, 3, 3)."""
    is_stored = stored_side(obj, host_surface)
    triangles = host_surface.triangles[:, [0, 2, 1]] if is_stored else host_surface.triangles
    if patch is not None:
        return triangles[:0] if patch.empty else triangles[np.unique(patch.face_triangle)]
    h_uid = getattr(host_surface, "host_uid", id(host_surface))
    uid = getattr(obj, "session_uid", None)
    cached_tris = _last_patch_tris.get(uid) if uid is not None else None
    if cached_tris is not None and cached_tris[0] == h_uid and cached_tris[1] == host_surface.geom_digest \
            and cached_tris[2] == is_stored and np.allclose(cached_tris[3], np.array(obj.matrix_world), atol=1e-7):
        idx = cached_tris[4]
        return triangles[:0] if len(idx) == 0 else triangles[idx]
    settings = obj.angelo_decal
    projection = str(getattr(settings, "projection", "PLANAR") or "PLANAR").upper()
    angle_deg = min(float(settings.angle), 89.9) if projection == "PLANAR" else min(float(settings.angle), 180.0)
    box = np.array(obj.matrix_world)
    if projection == "CONFORM":
        cached = _chart_cache.get(uid)
        crease_rad = math.radians(float(getattr(settings, "crease", 75.0)))
        sig = (round(angle_deg, 3), round(crease_rad, 4), not is_stored)
        chart = cached[3] if (cached is not None and cached[0] == h_uid
                              and cached[1] == host_surface.geom_digest and cached[2] == sig) else None
        patch = geo.project(
            triangles, box, settings.offset, math.radians(angle_deg),
            bounds=None if is_stored else host_surface.bounds,
            projection="CONFORM", crease_angle=crease_rad,
            adjacency=None if is_stored else host_surface.adjacency_for_box(box),
            tri_vertices=None if is_stored else host_surface.tri_vertices,
            chart=chart,
        )
    else:
        patch = geo.project(triangles, box, settings.offset, math.radians(angle_deg),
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
    patch, drawn, stamp = _project(settings, host_surface, box, decal_uid=obj.session_uid)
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
    if stamp is not None and not patch.empty:
        settings[AS_DRAWN] = stamp
    _new_mesh_data(obj, patch, host_surface, item, drawn)
    _put_bounded(_geom_state, obj.session_uid, (host.session_uid, host_surface.geom_digest,
                                                host_surface.shading_digest,
                                                patch.vertex_triangle, patch.vertex_bary))
    uniq_tris = np.unique(patch.face_triangle) if not patch.empty else np.zeros(0, dtype=np.int64)
    _put_bounded(_last_patch_tris, obj.session_uid, (host_surface.host_uid, host_surface.geom_digest,
                                                     not drawn, box.copy(), uniq_tris))
    _follow_deformation(obj, host)
    settings.coverage = patch.coverage
    return patch


def sync_weathering_only(obj, depsgraph=None):
    """Fast path when ONLY host weathering attributes changed (geometry, normals, UVs, colors, materials unchanged)."""
    settings = obj.angelo_decal
    host = settings.host
    if host is None or not settings.is_decal or obj.mode != 'OBJECT':
        return False
    prev = _geom_state.get(obj.session_uid)
    if prev is None or prev[0] != host.session_uid:
        return False
    host_surface = surface(host, depsgraph)
    if (host_surface.geom_digest != prev[1] or host_surface.shading_digest != prev[2]
            or len(obj.data.vertices) != len(prev[3])):
        return False
    _sync_weathering_attrs(obj.data, host_surface, prev[3], prev[4])
    obj.data.update()
    return True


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
    from . import decal_props
    decal_props.ensure_registered()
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
    settings.projection = spec.get("projection", "PLANAR")
    settings.angle = spec.get("angle", 175.0 if settings.projection == "CONFORM" else 80.0)
    settings.crease = spec.get("crease", 75.0)
    settings.fade = spec.get("fade", 0.0)
    settings.roughness = spec.get("roughness", controls_mod.DEFAULT_ROUGHNESS)
    settings.normal_strength = spec.get("normal_strength", controls_mod.DEFAULT_NORMAL_STRENGTH)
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
    smooth = str(spec.get("projection", "PLANAR") or "PLANAR").upper() == "CONFORM"
    for item, (width, height), (ou, ov) in _layout(spec, host_surface.diagonal):
        depth = spec["depth"] or max(width, height) * 0.5
        guess = point + base[:, 0] * ou + base[:, 1] * ov
        found = _ray_to_surface(host_surface, guess + normal * max(depth, host_surface.diagonal * 0.05), -normal,
                                smooth=smooth)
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
