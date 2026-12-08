# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks of the bevel one-shot tests (``oneshot-bevel-widen``, ``oneshot-bevel-remove``, ``oneshot-detail-set``).

Each reads the evaluated geometry in world space, so a modifier and applied geometry count alike when a person would
see the same, and none uses Angelo's own bevel or detail code: the measurements are written from the shapes alone.

* ``box_bevel``: an axis-aligned box's edge bevel: its width (the flat faces' rims, on every face pair), its segments
  (the points of one cross-section of a vertical edge's strip) and, for ``round``, that cross-section on a quarter
  circle; also no open edges.
* ``sharp_prism``: every face lies on an axis plane (no bevel or chamfer left), the size and volume are the sharp
  shape's.
* ``set_in``: the detail is part of the surface: no visible separate detail object, the surface one closed piece
  (objects merely joined keep two), its volume grown by about the detail's (the start dome's volume is recomputed),
  the detail standing out of it (its highest point at least 0.8 of its height above the surface, radially), and the
  shading of the surface around the seam still the smooth surface's: the evaluated corner normals there radial, within
  ``max_degrees``.
"""

import math

import bevel_scenes


def _world_mesh(bpy, depsgraph, obj):
    """A bmesh of ``obj``'s evaluated mesh in world space (indices set); the caller frees it."""
    import bmesh
    evaluated = obj.evaluated_get(depsgraph)
    bm = bmesh.new()
    bm.from_mesh(evaluated.to_mesh())
    evaluated.to_mesh_clear()
    bm.transform(obj.matrix_world)
    bm.normal_update()
    bm.verts.index_update()
    return bm


def _one(scene, target):
    import scenario_checks
    # Visible ones only: a hidden copy kept as a backup is not what a person sees.
    found = [obj for obj in scenario_checks.scene_objects(scene, target) if obj.type == 'MESH' and obj.visible_get()]
    return found[0] if len(found) == 1 else None, len(found)


def _non_manifold(bm):
    return sum(1 for edge in bm.edges if len(edge.link_faces) != 2)


def box_bevel_measure(points):
    """``(width, widths, segments, roundness)`` of an axis-aligned box's edge bevel from its vertex positions.

    The flat face on +A ends ``width`` before the box's half-size along each other axis B: of the points on that face
    (|a| = half-size), the largest |b| below the half-size is half-size minus the width. The segments are the points of
    the cross-section where a vertical edge's strip meets the top bevel's (|z| = half-size - width, in one quadrant),
    less one; ``roundness`` is their largest distance from a quarter circle of radius ``width``, as a share of it.
    """
    low = [min(p[axis] for p in points) for axis in range(3)]
    high = [max(p[axis] for p in points) for axis in range(3)]
    centre = [(a + b) / 2 for a, b in zip(low, high)]
    half = [(b - a) / 2 for a, b in zip(low, high)]
    local = [[abs(p[axis] - centre[axis]) for axis in range(3)] for p in points]
    widths = []
    for a in range(3):
        on_face = [p for p in local if abs(p[a] - half[a]) < 1e-4]
        for b in range(3):
            if b == a:
                continue
            inside = [p[b] for p in on_face if p[b] < half[b] - 1e-4]
            if inside:
                widths.append(half[b] - max(inside))
    if not widths:
        return 0.0, [], 0, None
    widths.sort()
    width = widths[len(widths) // 2]
    tol = max(2e-4, 0.02 * width)
    section = {(round(p[0], 4), round(p[1], 4)) for p, raw in zip(local, points)
               if abs(p[2] - (half[2] - width)) < tol and p[0] >= half[0] - width - tol and p[1] >= half[1] - width - tol
               and raw[0] >= centre[0] and raw[1] >= centre[1]}
    roundness = None
    if section and width > 0:
        cx, cy = half[0] - width, half[1] - width
        roundness = max(abs(math.hypot(x - cx, y - cy) - width) for x, y in section) / width
    return width, widths, max(len(section) - 1, 0), roundness


def _check_box_bevel(bpy, scene, depsgraph, check):
    obj, count = _one(scene, check["target"])
    if obj is None:
        return False, {"objects": count, "why": "not exactly one matching mesh object"}
    bm = _world_mesh(bpy, depsgraph, obj)
    try:
        width, widths, segments, roundness = box_bevel_measure([tuple(v.co) for v in bm.verts])
        open_edges = _non_manifold(bm)
    finally:
        bm.free()
    spread = (widths[-1] - widths[0]) if widths else None
    detail = {"object": obj.name, "width": round(width, 4), "width_spread": spread and round(spread, 4),
              "segments": segments, "roundness": roundness and round(roundness, 3), "open_edges": open_edges,
              "wanted": {"width": check["width"], "segments": check["segments"], "round": check.get("round", False)}}
    passed = (abs(width - check["width"]) <= check.get("tolerance", 0.003) and spread is not None
              and spread <= check.get("tolerance", 0.003) and segments == check["segments"] and open_edges == 0)
    if check.get("round"):
        passed = passed and roundness is not None and roundness <= check.get("max_roundness", 0.15)
    return passed, detail


def _check_sharp_prism(bpy, scene, depsgraph, check):
    obj, count = _one(scene, check["target"])
    if obj is None:
        return False, {"objects": count, "why": "not exactly one matching mesh object"}
    bm = _world_mesh(bpy, depsgraph, obj)
    try:
        worst, slanted = 0.0, 0
        for face in bm.faces:
            n = face.normal
            off = math.degrees(math.acos(min(1.0, max(abs(n.x), abs(n.y), abs(n.z)))))
            worst = max(worst, off)
            slanted += off > check.get("max_degrees", 1.0)
        size = [max(v.co[a] for v in bm.verts) - min(v.co[a] for v in bm.verts) for a in range(3)]
        volume = abs(bm.calc_volume())
        open_edges = _non_manifold(bm)
    finally:
        bm.free()
    want = check["volume"]
    detail = {"object": obj.name, "slanted_faces": slanted, "worst_degrees": round(worst, 2),
              "size": [round(s, 4) for s in size], "volume": round(volume, 6), "sharp_volume": round(want, 6),
              "open_edges": open_edges}
    passed = (slanted == 0 and open_edges == 0 and abs(volume - want) <= check.get("volume_share", 0.01) * want
              and all(abs(a - b) <= check.get("tolerance", 0.002) for a, b in zip(size, check["size"])))
    return passed, detail


def _pieces(bm):
    """Connected pieces of a mesh (vertices joined by edges): an object joined without a union keeps two."""
    seen, pieces = set(), 0
    for start in bm.verts:
        if start.index in seen:
            continue
        pieces += 1
        stack = [start]
        seen.add(start.index)
        while stack:
            for edge in stack.pop().link_edges:
                for vert in edge.verts:
                    if vert.index not in seen:
                        seen.add(vert.index)
                        stack.append(vert)
    return pieces


def _visible_separately(bpy, scene, name):
    obj = scene.objects.get(name)
    return obj is not None and obj.visible_get() and obj.type == 'MESH'


def _check_set_in(bpy, scene, depsgraph, check):
    from mathutils import Vector
    obj, count = _one(scene, check["target"])
    if obj is None:
        return False, {"objects": count, "why": "not exactly one matching mesh object"}
    centre, radius = Vector(check["centre"]), check["radius"]
    out = Vector(check["direction"]).normalized()
    seat = centre + out * radius
    bm = _world_mesh(bpy, depsgraph, obj)
    try:
        volume = abs(bm.calc_volume())
        open_edges = _non_manifold(bm)
        pieces = _pieces(bm)
        # How far the detail stands out: the largest height above the sphere (radially), so a detail bent with the
        # surface's curve and a rigid one count alike (along one axis, a bent detail's rim would read low).
        reach = max((v.co - centre).length for v in bm.verts)
    finally:
        bm.free()
    # The shading a person sees: the evaluated mesh's own corner normals (smooth, flat, sharp edges, custom normals).
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix, rotation = obj.matrix_world, obj.matrix_world.to_3x3().inverted().transposed()
        normals = mesh.corner_normals
        worst, counted = 0.0, 0
        for corner, loop in enumerate(mesh.loops):
            co = matrix @ mesh.vertices[loop.vertex_index].co
            if (co - seat).length > check["near"] or abs((co - centre).length - radius) > check.get("on", 0.004):
                continue   # Not the surface around the seam.
            truth = (co - centre).normalized()
            normal = (rotation @ normals[corner].vector).normalized()
            if normal.dot(truth) < 0.5:
                continue   # The detail's own wall at the seam: not the surface.
            worst = max(worst, math.degrees(normal.angle(truth)))
            counted += 1
    finally:
        evaluated.to_mesh_clear()
    grown = volume - dome_volume()
    detail = {"object": obj.name, "separate_detail_visible": _visible_separately(bpy, scene, check["detail"]),
              "pieces": pieces, "open_edges": open_edges, "volume_grown": round(grown, 6), "detail_volume": round(check["detail_volume"], 6),
              "reach_above_surface": round(reach - radius, 4), "seam_corners": counted,
              "seam_worst_degrees": round(worst, 2)}
    low, high = check.get("volume_range", (0.4, 2.0))
    passed = (not detail["separate_detail_visible"] and pieces == 1 and open_edges == 0
              and low * check["detail_volume"] <= grown <= high * check["detail_volume"]
              and reach - radius >= 0.8 * check["height"] and counted > 0 and worst <= check["max_degrees"])
    return passed, detail


def dome_volume():
    """The start dome's own volume (the same 32 x 16 sphere), computed as the check runs."""
    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=bevel_scenes.DOME_RADIUS)
    try:
        return abs(bm.calc_volume())
    finally:
        bm.free()


CHECKS = {"box_bevel": _check_box_bevel, "sharp_prism": _check_sharp_prism, "set_in": _check_set_in}
