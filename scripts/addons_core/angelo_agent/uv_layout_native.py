# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native C++ Edit-Mode BMesh helpers for ``uv_layout`` with transparent Python fallback."""

import sys


def _mod():
    bpy_mod = sys.modules.get("_bpy")
    if bpy_mod is None:
        try:
            import _bpy as bpy_mod
        except ImportError:
            return None
    return getattr(bpy_mod, "_angelo_uv_inspect", None)


def islands_metrics(obj, face_groups, uv_map=""):
    """Return ``[(uv_area, world_area), ...]`` via C++ BMesh pass, or ``None`` to fall back."""
    fn = getattr(_mod(), "editmesh_islands_metrics", None)
    if fn is None:
        return None
    try:
        return fn(obj, face_groups, uv_map)
    except (TypeError, RuntimeError, ValueError, IndexError):
        return None


def transform_uvs(obj, face_indices, factor, off_u, off_v, *, move_to_center=False, uv_map=""):
    """Scale/offset or re-center an island's active UVs in C++; returns True on success."""
    fn = getattr(_mod(), "editmesh_transform_uvs", None)
    if fn is None:
        return False
    try:
        fn(obj, face_indices, float(factor), float(off_u), float(off_v), bool(move_to_center), uv_map)
        return True
    except (TypeError, RuntimeError, ValueError, IndexError, AttributeError):
        return False


def select_faces(obj, face_indices):
    """Select exactly ``face_indices`` on an edit mesh in C++; returns True on success."""
    fn = getattr(_mod(), "editmesh_select_faces", None)
    if fn is None:
        return False
    try:
        fn(obj, face_indices)
        return True
    except (TypeError, RuntimeError, ValueError, IndexError, AttributeError):
        return False


def uv_bounds(obj, face_indices, uv_map=""):
    """Return ``(min_u, min_v, max_u, max_v)`` of an island's UVs in C++, or ``None``."""
    fn = getattr(_mod(), "editmesh_uv_bounds", None)
    if fn is None:
        return None
    try:
        return fn(obj, face_indices, uv_map)
    except (TypeError, RuntimeError, ValueError, IndexError):
        return None


def measure_fixed(objects_by_name, meshes, fixed, subset=None):
    """Batch C++ ``(uv_area, world_area)`` lookup for ``fixed`` (all or ``subset`` indices)."""
    grouped = {}
    items_iter = ((k, fixed[k]) for k in subset) if subset is not None else enumerate(fixed)
    for k, (name, indices) in items_iter:
        grouped.setdefault(name, []).append((k, indices))
    out = {}
    for name, items in grouped.items():
        obj = objects_by_name[name]
        layer = meshes[obj][1]
        res = islands_metrics(obj, [idx for _, idx in items], layer.name if layer is not None else "")
        if res is not None and len(res) == len(items):
            for (k, _), pair in zip(items, res):
                out[k] = pair
    return out


def scale_island(island, layer, factor, offset=(0.0, 0.0)):
    """Scale and offset an island's UVs in C++, falling back to BMesh Python loops."""
    if not transform_uvs(island.obj, [f.index for f in island.faces], factor, offset[0], offset[1],
                         uv_map=layer.name if layer is not None else ""):
        loops = [l for f in island.faces for l in f.loops]
        cu = sum(l[layer].uv.x for l in loops) / len(loops)
        cv = sum(l[layer].uv.y for l in loops) / len(loops)
        for loop in loops:
            uv = loop[layer].uv
            uv.x = (uv.x - cu) * factor + cu + offset[0]
            uv.y = (uv.y - cv) * factor + cv + offset[1]
    island.uv_area *= factor * factor


def move_island(island, layer, u, v):
    """Center an island on ``(u + 0.5, v + 0.5)`` in C++, falling back to BMesh Python loops."""
    if transform_uvs(island.obj, [f.index for f in island.faces], 1.0, u + 0.5, v + 0.5,
                     move_to_center=True, uv_map=layer.name if layer is not None else ""):
        return
    loops = [l for f in island.faces for l in f.loops]
    cu = sum(l[layer].uv.x for l in loops) / len(loops)
    cv = sum(l[layer].uv.y for l in loops) / len(loops)
    scale_island(island, layer, 1.0, (u + 0.5 - cu, v + 0.5 - cv))


def select_islands(objects, meshes, islands, update_edit_mesh):
    """Select exactly ``islands``' faces across ``objects`` in C++ with Python fallback."""
    by_obj = {}
    for island in islands:
        by_obj.setdefault(island.obj, []).extend(f.index for f in island.faces)
    for obj in objects:
        if not select_faces(obj, by_obj.get(obj, ())):
            chosen = {id(f) for island in islands if island.obj is obj for f in island.faces}
            bm = meshes[obj][0]
            for face in bm.faces:
                face.select_set(id(face) in chosen)
            bm.uv_select_sync_valid = False
        update_edit_mesh(obj.data, loop_triangles=False, destructive=False)


def island_bounds(island, layer):
    """Return ``(min_u, min_v, max_u, max_v)`` for ``island`` in C++ with Python fallback."""
    bounds = uv_bounds(island.obj, [f.index for f in island.faces], layer.name if layer is not None else "")
    if bounds is not None:
        return bounds
    us = [l[layer].uv.x for f in island.faces for l in f.loops]
    vs = [l[layer].uv.y for f in island.faces for l in f.loops]
    return min(us), min(vs), max(us), max(vs)
