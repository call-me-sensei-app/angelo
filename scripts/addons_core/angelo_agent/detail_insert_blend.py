# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blend the staged Insert Detail result at the Boolean seam."""
from . import mesh_buffers

def falloff(distance, blend):
    """Blend weight: 1 at the detail, 0 at ``blend`` away, smooth in between (smoothstep), 0 beyond."""
    if blend <= 0.0 or distance >= blend:
        return 0.0
    t = 1.0 - max(distance, 0.0) / blend
    return t * t * (3.0 - 2.0 * t)


def shading_snapshot(obj, matrix=None):
    """``obj``'s mesh as shaded, for reading one face's corner normals later: the corners' normals and vertices, the
    vertex positions and each face's first corner and corner count, read in bulk (no per-face Python)."""
    import numpy as np
    mesh = obj.data
    normals = np.empty(len(mesh.loops) * 3, dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", normals)
    corner_vertex = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corner_vertex)
    positions = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, positions)
    starts = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    totals = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", totals)
    matrix = (matrix if matrix is not None else obj.matrix_world).copy()
    return {"matrix": matrix, "normal_matrix": matrix.to_3x3().inverted().transposed(),
            "normals": normals.reshape(-1, 3), "corner_vertex": corner_vertex, "positions": positions.reshape(-1, 3),
            "starts": starts, "totals": totals}


def _face_shading(snapshot, index):
    """Face ``index`` of a shading snapshot: its corners' world positions and shading normals."""
    from mathutils import Vector
    start = int(snapshot["starts"][index])
    corners = range(start, start + int(snapshot["totals"][index]))
    matrix, normal_matrix = snapshot["matrix"], snapshot["normal_matrix"]
    positions = [matrix @ Vector(snapshot["positions"][snapshot["corner_vertex"][c]]) for c in corners]
    normals = [(normal_matrix @ Vector(snapshot["normals"][c])).normalized() for c in corners]
    return positions, normals


def _old_normal(point, positions, normals):
    """Interpolate on the face that contributed this corner. A neighboring sharp fan has its own normal."""
    from mathutils.interpolate import poly_3d_calc

    weights = poly_3d_calc(positions, point)
    blended = sum((n * w for n, w in zip(normals, weights)), normals[0] * 0.0)
    return blended.normalized() if blended.length > 1e-9 else None


def world_positions(mesh, matrix):
    import numpy as np

    local = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, local)
    return local.reshape(-1, 3) @ np.array(matrix.to_3x3()).T + np.array(matrix.translation)


def explicit_normals(mesh):
    """Keep explicit custom normals. Zero entries in tangent-space storage are automatic."""
    import numpy as np

    custom = mesh.attributes.get("custom_normal")
    if custom is None:
        return None
    normals = np.empty((len(mesh.loops), 3), dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", normals.reshape(-1))
    if custom.data_type == 'INT16_2D' and custom.domain == 'CORNER':
        values = np.empty(len(mesh.loops) * 2, dtype=np.int32)
        custom.data.foreach_get("value", values)
        automatic = ~np.any(values.reshape(-1, 2), axis=1)
        normals[automatic] = 0.0
    return normals


def blend_normals(mesh, matrix, origins, bounds, blend, old_normals, normal_name, *, free_normals=False):
    """Blend the surface near the joined detail. The Boolean's face origins define the seam."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    detail_faces = origins < 0
    world = world_positions(mesh, matrix)
    starts = np.empty(len(mesh.polygons), dtype=np.int32)
    totals = np.empty_like(starts)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    vertices = np.empty(len(mesh.loops), dtype=np.int32)
    edges = np.empty_like(vertices)
    mesh.loops.foreach_get("vertex_index", vertices)
    mesh.loops.foreach_get("edge_index", edges)
    corner_points = world[vertices]
    low, high = (np.minimum.reduceat(corner_points, starts, axis=0),
                 np.maximum.reduceat(corner_points, starts, axis=0))
    candidates = np.flatnonzero(~detail_faces & np.all(high >= bounds[0] - blend, axis=1) &
                                np.all(low <= bounds[1] + blend, axis=1))

    # Only vertices of detail faces are marshalled to Python for the footprint BVH.
    on_detail = np.repeat(detail_faces, totals)
    used, remapped = np.unique(vertices[on_detail], return_inverse=True)
    polygons = np.split(remapped, np.cumsum(totals[detail_faces])[:-1])
    footprint = BVHTree.FromPolygons(world[used].tolist(), [polygon.tolist() for polygon in polygons])

    written = np.zeros((len(mesh.loops), 3), dtype=np.float32)
    if normal_name is not None:
        payload = mesh.attributes[normal_name]
        payload.data.foreach_get("vector", written.reshape(-1))
        mesh.attributes.remove(payload)
    part_edges = np.zeros(len(mesh.edges), dtype=np.bool_)
    surface_edges = np.zeros_like(part_edges)
    part_edges[edges[on_detail]] = True
    surface_edges[edges[~on_detail]] = True
    sharp = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", 'BOOLEAN', 'EDGE')
    values = np.empty_like(part_edges)
    sharp.data.foreach_get("value", values)
    sharp.data.foreach_set("value", values | (part_edges & surface_edges))
    mesh.update()

    normal_matrix = matrix.to_3x3().inverted().transposed()
    to_local = matrix.to_3x3().transposed()
    falloffs, source_faces, samples = {}, {}, {}
    normals = mesh.corner_normals
    count = 0
    for face in candidates:
        source = int(origins[face]) - 1
        for corner in range(starts[face], starts[face] + totals[face]):
            vertex = int(vertices[corner])
            point = Vector(world[vertex])
            if vertex not in falloffs:
                hit, _normal, _index, distance = footprint.find_nearest(point, blend)
                falloffs[vertex] = falloff(distance, blend) if hit is not None else 0.0
            weight = falloffs[vertex]
            if not weight:
                continue
            key = (vertex, source)
            if key not in samples:
                if source not in source_faces:
                    source_faces[source] = _face_shading(old_normals, source)
                samples[key] = _old_normal(point, *source_faces[source])
            old = samples[key]
            if old is None:
                continue
            requested = Vector(written[corner])
            current = (normal_matrix @ (requested if requested.length_squared else normals[corner].vector)).normalized()
            written[corner] = tuple((to_local @ current.lerp(old, weight)).normalized())
            count += 1

    if free_normals:
        # Free normals apply to every corner. Use the automatic direction for corners without a payload.
        automatic = np.empty_like(written)
        normals.foreach_get("vector", automatic.reshape(-1))
        unset = ~np.any(written, axis=1)
        written[unset] = automatic[unset]
        layer = mesh.attributes.new("custom_normal", 'FLOAT_VECTOR', 'CORNER')
        layer.data.foreach_set("vector", written.reshape(-1))
    elif count or normal_name is not None:
        mesh.normals_split_custom_set(written.tolist())
    return count
