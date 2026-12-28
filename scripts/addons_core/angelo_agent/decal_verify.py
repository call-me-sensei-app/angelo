# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measured facts about a decal on its host, for the placement checks (``decal_ops``) and the person's notice.

Contract: doc/angelo/decals.rst, "Checks". Everything is measured on the result, never taken from the request:

* ``lift_min`` / ``lift_max``: each decal vertex's distance in the world to the nearest of the host triangles its
  patch comes from, signed by its side, divided by the decal's lift.
* ``normal_error_deg``: the largest angle between the decal's shading normals and the host's at the same points.
* ``stretch`` / ``stretch_p95``: vectorized metric Jacobian stretch ``max(s1, 1/s2)`` mapping decal metric UV
  (``u * width, v * height``) to world 3D, filtering clipped sliver triangles so float32 UVs never cause spikes.
* ``coverage``: the share of the decal's footprint with surface under it.
* ``same_layer_overlaps``: other decals on the host whose boxes overlap this one on the same layer.
* ``host``: the host's base counts, UV map names and modifier stack, for the before/after comparison.
Main thread only.
"""

import math

import bpy
import numpy as np

from . import decal, decal_material, decal_material_controls as controls_mod, mesh_buffers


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


def _mesh_stretch(mesh, world, corner_vertex, starts, totals, matrix):
    """Vectorized metric UV->world Jacobian stretch ``(stretch_max, stretch_p95)`` ignoring tiny clipped slivers."""
    uv_layer = mesh.uv_layers.get(decal_material.UV_NAME)
    if uv_layer is None or not len(starts):
        return 1.0, 1.0
    width = float(np.linalg.norm(matrix[:3, 0]))
    height = float(np.linalg.norm(matrix[:3, 1]))
    if width <= 1e-12 or height <= 1e-12:
        return 1.0, 1.0

    loops = len(mesh.loops)
    uv_flat = np.empty(loops * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", uv_flat)
    uv = uv_flat.reshape(-1, 2)
    uv_m = np.column_stack((uv[:, 0] * width, uv[:, 1] * height))

    # Build a fan of triangles (c0, c_k, c_{k+1}) or pick the largest-area triple per polygon cleanly in NumPy.
    # For each polygon (almost all 3..6 corners), the first 3 corners (s, s+1, s+2) give exact affine Jacobian.
    ok_poly = totals >= 3
    if not np.any(ok_poly):
        return 1.0, 1.0
    s0 = starts[ok_poly]
    p0 = world[corner_vertex[s0]]
    p1 = world[corner_vertex[s0 + 1]]
    p2 = world[corner_vertex[s0 + 2]]
    q0 = uv_m[s0]
    q1 = uv_m[s0 + 1]
    q2 = uv_m[s0 + 2]

    dq1 = q1 - q0
    dq2 = q2 - q0
    det_uv = dq1[:, 0] * dq2[:, 1] - dq1[:, 1] * dq2[:, 0]
    area_uv = 0.5 * np.abs(det_uv)
    dp1 = p1 - p0
    dp2 = p2 - p0
    area_3d = 0.5 * np.linalg.norm(np.cross(dp1, dp2), axis=1)

    # Filter clipped slivers whose area is tiny relative to the decal footprint or median face area.
    area_floor = max(1e-12 * width * height, 1e-4 * float(np.median(area_3d)) if len(area_3d) else 0.0)
    valid = (area_3d > area_floor) & (area_uv > area_floor * 0.1) & np.isfinite(det_uv) & (np.abs(det_uv) > 1e-24)
    if not np.any(valid):
        # Relax to scale-only threshold if every face was tiny.
        tiny_floor = 1e-12 * width * height
        valid = (area_3d > tiny_floor) & (area_uv > tiny_floor * 0.1) & np.isfinite(det_uv) & (np.abs(det_uv) > 1e-24)
    if not np.any(valid):
        return 1.0, 1.0

    dq1, dq2, det_uv = dq1[valid], dq2[valid], det_uv[valid]
    dp1, dp2 = dp1[valid], dp2[valid]
    inv_det = 1.0 / det_uv
    # World derivatives wrt metric UV (du, dv): columns of 3x2 Jacobian J = [dP/du, dP/dv].
    ju = (dp1 * dq2[:, 1:2] - dp2 * dq1[:, 1:2]) * inv_det[:, None]
    jv = (dp2 * dq1[:, 0:1] - dp1 * dq2[:, 0:1]) * inv_det[:, None]
    # Singular values of 3x2 J from 2x2 symmetric G = J^T J = [[a, b], [b, c]].
    a = np.einsum("ij,ij->i", ju, ju)
    b = np.einsum("ij,ij->i", ju, jv)
    c = np.einsum("ij,ij->i", jv, jv)
    tr = a + c
    disc = np.sqrt(np.maximum((a - c) ** 2 + 4.0 * b * b, 0.0))
    s1 = np.sqrt(np.maximum(0.5 * (tr + disc), 0.0))
    s2 = np.sqrt(np.maximum(0.5 * (tr - disc), 0.0))
    stretches = np.maximum(s1, 1.0 / np.maximum(s2, 1e-9))
    stretches = stretches[np.isfinite(stretches)]
    if not len(stretches):
        return 1.0, 1.0
    return round(float(stretches.max()), 4), round(float(np.percentile(stretches, 95)), 4)


def decal_facts(obj, depsgraph=None, patch=None, _flush=True):
    if _flush:
        from . import decal_props
        decal_props.flush(obj=obj)
    settings = obj.angelo_decal
    host = settings.host
    mesh = obj.data
    facts = {
        "name": obj.name, "item": settings.item, "host": host.name if host else "", "layer": settings.layer,
        "projection": getattr(settings, "projection", "PLANAR"),
        "angle": round(float(getattr(settings, "angle", 80.0)), 2),
        "crease": round(float(getattr(settings, "crease", 75.0)), 2),
        "fade": round(float(getattr(settings, "fade", 0.0)), 2),
        "finish": getattr(settings, "finish", "HOST"),
        "opacity": round(float(getattr(settings, "opacity", 1.0)), 4),
        "roughness": round(float(getattr(settings, "roughness", controls_mod.DEFAULT_ROUGHNESS)), 4),
        "normal_strength": round(float(getattr(settings, "normal_strength", controls_mod.DEFAULT_NORMAL_STRENGTH)), 4),
        "lift_m": settings.offset, "vertices": len(mesh.vertices), "faces": len(mesh.polygons),
        "coverage": round(settings.coverage, 4), "stretch": 1.0, "stretch_p95": 1.0,
        "lift_min": None, "lift_max": None, "normal_error_deg": None, "same_layer_overlaps": [],
    }
    if facts["projection"] == "CONFORM":
        rep = decal.last_unfold_report(obj)
        if rep is not None:
            facts["unfold_report"] = rep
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
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from .decal_surface import closest_on_triangle
    read = decal.read_triangles(obj, surface, patch=patch)
    if len(read):
        tree = BVHTree.FromPolygons(read.reshape(-1, 3).tolist(), np.arange(len(read) * 3).reshape(-1, 3).tolist(),
                                    all_triangles=True)
        for point in world:
            corners = read[tree.find_nearest(Vector(point))[2]]
            away = point - closest_on_triangle(corners, point)
            length = float(np.linalg.norm(away))
            normal = np.cross(corners[1] - corners[0], corners[2] - corners[0])
            facing = float(away @ normal) / max(float(np.linalg.norm(normal)), 1e-30)
            lifts.append(length if facing >= -1e-6 * max(length, 1e-30) else -length)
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
    starts = np.empty(len(mesh.polygons), dtype=np.int64)
    totals = np.empty(len(mesh.polygons), dtype=np.int64)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    facts["stretch"], facts["stretch_p95"] = _mesh_stretch(mesh, world, corner_vertex, starts, totals, matrix)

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
