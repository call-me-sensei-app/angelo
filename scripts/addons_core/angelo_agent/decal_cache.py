# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded runtime caches for decal host surfaces, Conform charts and unfold telemetry.

Split from ``decal`` to keep every decal module within the 500-line budget; ``decal`` re-exports the
public API (``surface``, ``forget``, ``last_unfold_report``, ``prune_dead_caches``). Main thread only.
"""

import math
import bpy
import numpy as np

from . import decal_geometry as geo, decal_material_controls as controls_mod
from .decal_surface import HostSurface

DEFORMERS = frozenset({"ARMATURE", "LATTICE", "MESH_DEFORM", "SURFACE_DEFORM", "HOOK", "CURVE", "CAST", "WAVE",
                       "SIMPLE_DEFORM", "LAPLACIANDEFORM", "WARP", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "NODES"})
DEFORM_NAME = "Angelo Decal Deform"

_cache = {}            # Host session_uid -> HostSurface, dropped when geometry or transform changes.
_chart_cache = {}      # Decal session_uid -> (host_uid, geom_digest, projection_sig, UnfoldChart)
_geom_state = {}       # Decal session_uid -> (host_uid, geom_digest, shading_digest, v_tri, v_bary)
_unfold_reports = {}   # Decal session_uid -> last CONFORM unfold_report dict
_last_patch_tris = {}  # Decal session_uid -> (host_uid, geom_digest, unique face_triangle int64 array)

_MAX_SURFACE_CACHE_ENTRIES = 8
_MAX_SURFACE_CACHE_BYTES = 256 * 1024 * 1024
_MAX_DECAL_CACHE_ENTRIES = 64


def _put_bounded(store, key, value, limit=_MAX_DECAL_CACHE_ENTRIES):
    store.pop(key, None)
    store[key] = value
    while len(store) > limit:
        store.pop(next(iter(store)))


def last_unfold_report(obj):
    return _unfold_reports.get(getattr(obj, "session_uid", None))


def prune_dead_caches(live_uids):
    """Drop cache entries whose decal objects were deleted."""
    for store in (_chart_cache, _geom_state, _unfold_reports, _last_patch_tris):
        for uid in [k for k in store if k not in live_uids]:
            store.pop(uid, None)


def _surface_bytes(surf):
    total = 0
    for attr in ("world", "triangles", "corner_normals", "tri_vertices", "tri_loops",
                 "tri_polygons", "tri_materials", "_local"):
        arr = getattr(surf, attr, None)
        if hasattr(arr, "nbytes"):
            total += int(arr.nbytes)
    for b in getattr(surf, "bounds", ()) or ():
        if hasattr(b, "nbytes"):
            total += int(b.nbytes)
    adj = getattr(surf, "_adjacency", None)
    if adj is not None:
        for attr in ("neighbor_tri", "neighbor_edge", "tri_normals", "welded_vertices"):
            arr = getattr(adj, attr, None)
            if hasattr(arr, "nbytes"):
                total += int(arr.nbytes)
    return total


def _evict_surfaces():
    total_b = sum(_surface_bytes(s) for s in _cache.values())
    while len(_cache) > 1 and (len(_cache) > _MAX_SURFACE_CACHE_ENTRIES or total_b > _MAX_SURFACE_CACHE_BYTES):
        evicted = _cache.pop(next(iter(_cache)))
        total_b -= _surface_bytes(evicted)


def surface(host, depsgraph=None):
    """The host's ``HostSurface``, read again when dropped or when name/transform/vertex count changed."""
    found = _cache.get(host.session_uid)
    if found is None or not found.matches(host):
        found = HostSurface(host, depsgraph or bpy.context.evaluated_depsgraph_get())
        _cache.pop(host.session_uid, None)
        _cache[host.session_uid] = found
        _evict_surfaces()
    return found


def forget(host_uid=None, keep_geom_state=False):
    """Drop a host's cached surface, by its ``session_uid`` (all of them with None)."""
    if host_uid is None:
        _cache.clear()
        _chart_cache.clear()
        _unfold_reports.clear()
        _last_patch_tris.clear()
        if not keep_geom_state:
            _geom_state.clear()
    else:
        _cache.pop(host_uid, None)
        for store in (_chart_cache, _last_patch_tris):
            for uid in [k for k, v in store.items() if v[0] == host_uid]:
                store.pop(uid, None)
        if not keep_geom_state:
            for uid in [k for k, v in _geom_state.items() if v[0] == host_uid]:
                _geom_state.pop(uid, None)


def deforming(host):
    """Whether ``host``'s surface can change from frame to frame (shape keys or deforming modifiers)."""
    return bool(getattr(host.data, "shape_keys", None)) or any(m.type in DEFORMERS for m in host.modifiers)


def follow_deformation(obj, host):
    """Bind or remove a Surface Deform modifier so the decal follows animated/rigged hosts."""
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
            bpy.ops.object.surfacedeform_bind(modifier=modifier.name)
        bpy.ops.object.surfacedeform_bind(modifier=modifier.name)


def sync_weathering_attrs(mesh, host_surface, vertex_triangle, vertex_bary):
    """Interpolate host ``angelo_w_*`` weathering attributes onto the decal mesh."""
    wanted_names = {name for name, _dtype, _vals in getattr(host_surface, "weathering_attrs", ())}
    stale_names = [a.name for a in mesh.attributes if a.name.startswith("angelo_w_") and a.name not in wanted_names]
    for sname in stale_names:
        attr = mesh.attributes.get(sname)
        if attr is not None:
            mesh.attributes.remove(attr)
    if not wanted_names or not len(mesh.vertices):
        return
    for name, data_type, data in host_surface.weathering_attrs:
        attr = mesh.attributes.get(name)
        if attr is None or attr.domain != 'POINT' or attr.data_type != data_type:
            if attr is not None:
                mesh.attributes.remove(attr)
            attr = mesh.attributes.new(name, data_type, 'POINT')
        values = geo.interpolate(data[host_surface.tri_vertices], vertex_triangle, vertex_bary)
        if data_type == 'FLOAT':
            attr.data.foreach_set("value", values.astype(np.float32).ravel())
        else:
            attr.data.foreach_set("vector", values.astype(np.float32).ravel())


def write_fade_attr(mesh, obj, world_normals):
    """Store per-corner fade amount (0 = visible, 1 = faded) so Surface Deform meshes keep steady edges."""
    settings = obj.angelo_decal
    fade_deg = float(getattr(settings, "fade", 0.0))
    existing = mesh.attributes.get(controls_mod.FADE_ATTR)
    if fade_deg <= controls_mod.DEFAULT_TOL:
        if existing is not None:
            mesh.attributes.remove(existing)
        return
    projection = str(getattr(settings, "projection", "PLANAR") or "PLANAR").upper()
    limit_deg = min(float(settings.angle), 89.9) if projection == "PLANAR" else min(float(settings.angle), 180.0)
    band = min(fade_deg, limit_deg)
    z_axis = np.array(obj.matrix_world)[:3, 2]
    z_axis = z_axis / max(float(np.linalg.norm(z_axis)), 1e-30)
    wn = world_normals / np.maximum(np.linalg.norm(world_normals, axis=1, keepdims=True), 1e-30)
    ang_deg = np.degrees(np.arccos(np.clip(wn @ z_axis, -1.0, 1.0)))
    start = limit_deg - band
    if band <= 1e-6:
        fade_vals = (ang_deg >= limit_deg).astype(np.float32)
    else:
        t = np.clip((ang_deg - start) / band, 0.0, 1.0)
        fade_vals = (t * t * (3.0 - 2.0 * t)).astype(np.float32)
    if existing is None or existing.domain != 'CORNER' or existing.data_type != 'FLOAT':
        if existing is not None:
            mesh.attributes.remove(existing)
        existing = mesh.attributes.new(controls_mod.FADE_ATTR, 'FLOAT', 'CORNER')
    existing.data.foreach_set("value", fade_vals.ravel())
