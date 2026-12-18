# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measured facts about a decal on its host, for the placement checks (``decal_ops``) and the person's notice.

Contract: doc/angelo/decals.rst, "Checks". Everything is measured on the result, never taken from the request:

* ``lift_min`` / ``lift_max``: each decal vertex's distance in the world to the nearest of the host triangles its
  patch comes from (the ones its box's projection keeps faces of, in the order its mesh was read by: the host's faces
  as drawn, or a saved decal's stored order), from that triangle's closest point and signed by its side (a vertex
  over an edge reads its lift), divided by the decal's lift. 1 is exactly where it should be; under 0 is inside the
  host (hidden), far over 1 is floating.
* ``normal_error_deg``: the largest angle between the decal's shading normals and the host's at the same points
  (both interpolated per corner), so a decal that shades differently from its surface is caught.
* ``coverage``: the share of the decal's footprint with surface under it (an edge or a hole leaves it short).
* ``same_layer_overlaps``: other decals on the host whose boxes overlap this one on the same layer (they would
  fight in depth).
* ``host``: the host's base counts, UV map names and modifier stack, for the before/after comparison.
Main thread only.
"""

import math

import bpy
import numpy as np

from . import decal, mesh_buffers


def host_facts(host):
    mesh = host.data
    return {"vertices": len(mesh.vertices), "faces": len(mesh.polygons), "loops": len(mesh.loops),
            "uv_maps": [layer.name for layer in mesh.uv_layers],
            "materials": [slot.material.name if slot.material else "" for slot in host.material_slots],
            "modifiers": [[m.name, m.type] for m in host.modifiers]}


def _barycentric(point, triangle):
    a, b, c = triangle
    v0, v1, v2 = b - a, c - a, point - a
    d00, d01, d11 = v0 @ v0, v0 @ v1, v1 @ v1
    d20, d21 = v2 @ v0, v2 @ v1
    denominator = d00 * d11 - d01 * d01
    if abs(denominator) < 1e-30:
        return np.array([1.0, 0.0, 0.0])
    v = (d11 * d20 - d01 * d21) / denominator
    w = (d00 * d21 - d01 * d20) / denominator
    return np.clip(np.array([1.0 - v - w, v, w]), 0.0, 1.0)


def decal_facts(obj, depsgraph=None):
    settings = obj.angelo_decal
    host = settings.host
    mesh = obj.data
    facts = {"name": obj.name, "item": settings.item, "host": host.name if host else "", "layer": settings.layer,
             "lift_m": settings.offset, "vertices": len(mesh.vertices), "faces": len(mesh.polygons),
             "coverage": round(settings.coverage, 4), "lift_min": None, "lift_max": None,
             "normal_error_deg": None, "same_layer_overlaps": []}
    if host is None or not len(mesh.polygons):
        return facts
    surface = decal.surface(host, depsgraph)
    matrix = np.array(obj.matrix_world)
    count = len(mesh.vertices)
    local = np.empty(count * 3)
    mesh_buffers.read_positions(mesh, local)
    world = local.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    lifts = []
    graph = depsgraph or bpy.context.evaluated_depsgraph_get()
    # The clearance is measured in the world, among the host triangles the decal's patch comes from (its box's
    # projection keeps faces of them, in the order its mesh was read by: decal.read_triangles), to the nearest one's
    # closest point; its sign is that triangle's side. A surface the projection drops (a back-facing sheet, a
    # triangle past the box's corner) never answers, nor does the host's own space pick the triangle.
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from .decal_surface import closest_on_triangle
    read = decal.read_triangles(obj, surface)
    if len(read):
        tree = BVHTree.FromPolygons(read.reshape(-1, 3).tolist(), np.arange(len(read) * 3).reshape(-1, 3).tolist(),
                                    all_triangles=True)
        for point in world:
            corners = read[tree.find_nearest(Vector(point))[2]]
            away = point - closest_on_triangle(corners, point)
            length = float(np.linalg.norm(away))
            normal = np.cross(corners[1] - corners[0], corners[2] - corners[0])
            facing = float(away @ normal) / max(float(np.linalg.norm(normal)), 1e-30)
            lifts.append(length if facing >= -1e-6 * max(length, 1e-30) else -length)   # Over an edge: tangent, out.
    if lifts:
        lifts = np.array(lifts) / max(settings.offset, 1e-30)
        facts["lift_min"], facts["lift_max"] = round(float(lifts.min()), 4), round(float(lifts.max()), 4)

    loops = len(mesh.loops)
    corner_vertex = np.empty(loops, dtype=np.int64)
    mesh.loops.foreach_get("vertex_index", corner_vertex)
    normals = np.empty(loops * 3)
    mesh.corner_normals.foreach_get("vector", normals)
    normals = normals.reshape(-1, 3) @ np.linalg.inv(matrix[:3, :3])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-30)
    # The host's normal at each decal corner, from the host triangle under the decal face's centre (a clipped
    # face lies inside one triangle, so a crease's two triangles never get mixed up), at the corner's barycentric
    # weights in that triangle's plane.
    starts = np.empty(len(mesh.polygons), dtype=np.int64)
    totals = np.empty(len(mesh.polygons), dtype=np.int64)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    face_normals = np.empty(len(mesh.polygons) * 3)
    mesh.polygons.foreach_get("normal", face_normals)
    face_normals = face_normals.reshape(-1, 3) @ np.linalg.inv(matrix[:3, :3])
    face_normals /= np.maximum(np.linalg.norm(face_normals, axis=1, keepdims=True), 1e-30)
    worst = 0.0
    for face, (start, total) in enumerate(zip(starts, totals)):
        corners = range(start, start + total)
        centre = world[corner_vertex[list(corners)]].mean(axis=0) - face_normals[face] * settings.offset
        found = surface.find_nearest(centre, graph)
        if found is None:
            continue
        tri = found[2]
        triangle = surface.triangles[tri]
        for loop in corners:
            bary = _barycentric(world[corner_vertex[loop]], triangle)
            host_normal = bary @ surface.corner_normals[surface.tri_loops[tri]]
            host_normal /= max(np.linalg.norm(host_normal), 1e-30)
            cosine = max(-1.0, min(1.0, float(host_normal @ normals[loop])))
            worst = max(worst, math.degrees(math.acos(cosine)))
    facts["normal_error_deg"] = round(worst, 3)

    center = matrix[:3, 3]
    reach = np.linalg.norm(matrix[:3, :3], axis=0)[:2].sum() / 2
    for other in decal.decals_of(host):
        if other is obj or other.angelo_decal.layer != settings.layer:
            continue
        other_matrix = np.array(other.matrix_world)
        if np.linalg.norm(other_matrix[:3, 3] - center) < reach + np.linalg.norm(other_matrix[:3, :3],
                                                                                   axis=0)[:2].sum() / 2:
            facts["same_layer_overlaps"].append(other.name)
    return facts
