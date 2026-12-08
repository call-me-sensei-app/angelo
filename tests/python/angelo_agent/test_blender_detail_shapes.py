# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Detail Kit panels on faces that are not rectangles, in the running app (doc/angelo/detail_kit.rst, "Validation").

Background. Trapezoids, an uneven taper, skewed, concave, collapsed and straight-corner quads, a triangle and an
n-gon, each started at every corner (a trapezoid and the uneven taper in both windings), a warped quad, a tapered
cone and box: no detail point farther from the source surface than the depth reaches (the same check fires on the
output moved along its face), flat panels facing as their face does and covering exactly its area, the estimate
covering the panels made, and exact counts at Variation 0 where unequal strips and children decide them; a mixed
mesh whose unchosen long quads are never laid out, and choosing them refused; the release film's tapered box (Z
+-0.57 m on df60630). Writes detail-shapes.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from angelo_agent import detail_ops, detail_spec, detail_system, detail_ui  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def snapshot(obj):
    return {"digest": detail_system.mesh_digest(obj.data), "modifiers": [[m.name, m.type] for m in obj.modifiers]}


def panels(obj, **params):
    before = snapshot(obj)
    receipt = detail_ui.apply_panels(bpy.context, obj, params)
    checks = detail_ops.panel_checks(params, {"target": before}, {"target": snapshot(obj), "detail": receipt})
    failed = [c["name"] + ": " + c["detail"] for c in checks if not c["passed"]]
    check("panels_%s_agent_checks" % obj.name, not failed, "; ".join(failed))
    return receipt


def polygon_object(name, verts, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def rotations(face):
    """A face's corner order started at each of its corners: the panels may not depend on which edge comes first."""
    return [face[k:] + face[:k] for k in range(len(face))]


def farthest(source, points):
    """How far the farthest of ``points`` lies from ``source``: a planar polygon's corners (computed directly,
    ``off_polygon``) or a BVH tree (closed meshes; BVH nearest is off by millimetres inside metre-long slivers)."""
    if isinstance(source, list):
        return max(off_polygon(source, point) for point in points)
    return max(source.find_nearest(point)[3] for point in points)


def off_polygon(ring, point, lateral_only=False):
    """A point's distance from a planar polygon (corners ``ring``, any winding, convex or not), computed directly (no
    BVH; mathutils' float32): out of its plane and, projected into it, outside its outline."""
    origin = ring[0]   # Its normal summed over every corner, so a concave corner at ring[0] cannot turn it over.
    normal = sum(((ring[i] - origin).cross(ring[(i + 1) % len(ring)] - origin) for i in range(len(ring))), Vector())
    assert normal.length > 1e-9, "off_polygon needs a planar ring with positive area (a caller's precondition)"
    normal.normalize()
    across = max((v - origin for v in ring), key=lambda d: d.length).normalized()   # Never a collapsed edge.
    up = normal.cross(across)
    flat = [((v - origin).dot(across), (v - origin).dot(up)) for v in ring]
    x, y = (point - origin).dot(across), (point - origin).dot(up)
    inside = False
    for (x0, y0), (x1, y1) in zip(flat, flat[1:] + flat[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    lateral = 0.0 if inside else min(_segment(x, y, a, b) for a, b in zip(flat, flat[1:] + flat[:1]))
    if lateral_only:
        return lateral
    return (lateral ** 2 + (point - origin).dot(normal) ** 2) ** 0.5


def _segment(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / max(dx * dx + dy * dy, 1e-30)))
    return ((x - a[0] - t * dx) ** 2 + (y - a[1] - t * dy) ** 2) ** 0.5


def shapes():
    """Panels stay on their faces whatever the faces' shape (a convex quad is cut along its own edges, never as a
    rectangle; concave and degenerate quads are triangulated like n-gons): on trapezoids, an uneven taper, skewed,
    concave and collapsed quads, a triangle and an n-gon, each started at every corner, a tapered cone and box, no
    detail point is farther from the source surface than the depth reaches (the same test fires on the output moved
    0.2 m along its face: the negative control), every flat panel faces the way its face does, the estimate covers
    the panels made, and with nothing raised the panel tops and floor rings cover exactly the chosen area. A warped
    quad's panels follow its bilinear surface (as Subdivide Mesh does): within its own warp of Blender's triangles."""
    flat = {"trapezoid": [(0, 0, 0), (4, 0, 0), (3.2, 0, 1), (0.6, 0, 1)],
            "steep_trapezoid": [(0, 0, 0), (3, 0, 0), (2.2, 0, 0.6), (0.2, 0, 0.6)],
            "uneven_taper": [(0, 0, 0), (4, 0, 0), (4, 0, 1.5), (0, 0, 0.5)],
            "skewed_quad": [(0, 0, 0), (4, 0, 0), (4.9, 0, 1.1), (0.7, 0, 0.9)],
            "concave_quad": [(0, 0, 0), (8, 0, 0), (6, 0, 0.025), (0, 0, 1)],
            "collapsed_quad": [(0, 0, 0), (4, 0, 0), (4, 0, 0), (0, 0, 1)],
            "straight_corner": [(0, 0, 0), (2, 0, 0), (4, 0, 0), (0, 0, 1.5)],
            "triangle": [(0, 0, 0), (4, 0, 0), (0.3, 0, 1)],
            "equilateral": [(0, 0, 0), (1, 0, 0), (0.5, 0, 0.8660254)],
            "right_triangle": [(0, 0, 0), (1, 0, 0), (0, 0, 1)],
            "ngon": [(0, 0, 0), (4, 0, 0), (4, 0, 0.8), (2, 0, 1.4), (0, 0, 0.8)]}
    flat["uneven_taper_reversed"] = flat["uneven_taper"][::-1]   # The other winding: its normal turned over.
    flat["trapezoid_reversed"] = flat["trapezoid"][::-1]
    cases = [(name + "_%d" % k, verts, [face]) for name, verts in flat.items()
             for k, face in enumerate(rotations(list(range(len(verts)))))]
    warped = [(0, 0, 0), (4, 0, 0), (4, 1, 1), (0, 1, 0)]
    cases += [("warped_quad", warped, [[0, 1, 2, 3]]), ("cone", None, None), ("tapered_box", None, None)]
    for case, verts, faces in cases:
        fresh()
        if case == "cone":
            bpy.ops.mesh.primitive_cone_add(vertices=10, radius1=1.0, radius2=0.55, depth=3.0)
            obj = bpy.context.active_object
        elif case == "tapered_box":
            bpy.ops.mesh.primitive_cube_add(size=1.0)
            obj = bpy.context.active_object
            for v in obj.data.vertices:   # A long, low box whose top is smaller: every side a trapezoid.
                v.co.x *= 3.0 * (0.8 if v.co.z > 0 else 1.0)
                v.co.y *= 1.4 * (0.7 if v.co.z > 0 else 1.0)
                v.co.z *= 0.6
        else:
            obj = polygon_object(case, verts, faces)
        single = len(obj.data.polygons) == 1 and case != "warped_quad"
        source = [obj.data.vertices[i].co.copy() for i in obj.data.polygons[0].vertices] if single \
            else BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
        area = sum(poly.area for poly in obj.data.polygons)
        facing = obj.data.polygons[0].normal.copy()
        # A warped quad's own warp: how far apart its two diagonals' midpoints are (its two triangulations).
        slack = (Vector(warped[0]) + Vector(warped[2]) - Vector(warped[1]) - Vector(warped[3])).length / 2.0 \
            if case == "warped_quad" else 0.0
        for raised in (0.0, 0.6, "defaults"):
            while obj.modifiers:
                obj.modifiers.remove(obj.modifiers[0])
            if raised == "defaults":   # Every default, greebles (0.35) included (audit 2026-12-03 section 1).
                receipt = panels(obj, seed=11)
            else:
                receipt = panels(obj, panel_size=0.3, variation=0.5, gap=0.01, depth=0.02, raise_chance=raised,
                                 recess_chance=0.0, greeble_chance=0.0, seed=11)
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            # Flat panels lie on their faces (the gap ring inside each panel's own outline); raised ones within reach.
            reach = (detail_ops.DEPTH_REACH * receipt["depth"] if raised else 0.0) + 1e-4 + slack
            far = farthest(source, [v.co for v in mesh.vertices])
            label = "shape_%s_%s" % (case, "defaults" if raised == "defaults" else "raised" if raised else "flat")
            if single and raised == "defaults":   # Greebles and raised panels never reach past the face's outline.
                lateral = max(off_polygon(source, v.co, lateral_only=True) for v in mesh.vertices)
                check(label + "_inside_outline", lateral <= 1e-4, "%.5f m past the outline" % lateral)
            check(label + "_on_faces", far <= reach, "farthest point %.4f m from the faces, reach %.4f" % (far, reach))
            if not case.startswith("ngon"):   # An n-gon's estimate is not a bound (doc "Limits": triangulations).
                check(label + "_estimate_covers", receipt["estimate"] >= receipt["panels"],
                      "estimate %d, panels %d" % (receipt["estimate"], receipt["panels"]))
            if case == "trapezoid_0" and not raised:   # Negative control: the same test on the output moved along.
                moved = farthest(source, [v.co + Vector((0.2, 0.0, 0.0)) for v in mesh.vertices])
                check("shape_check_catches_an_offset", moved > reach, "moved output %.4f m off, reach %.4f"
                      % (moved, reach))
            if not raised and case != "warped_quad":   # Area adds up on flat faces only.
                roles = np.zeros(len(mesh.polygons), dtype=np.int32)
                mesh.attributes[detail_spec.ROLE_ATTRIBUTE].data.foreach_get("value", roles)
                keep = {detail_spec.ROLES["floor"], detail_spec.ROLES["top"]}
                covered = sum(poly.area for poly in mesh.polygons if roles[poly.index] in keep)
                check(label + "_tiles", abs(covered - area) <= 1e-3 * area,
                      "panels cover %.5f of %.5f m2" % (covered, area))
                if single:
                    turned = [poly.index for poly in mesh.polygons
                              if poly.area > 1e-9 and poly.normal.dot(facing) <= 0.0]
                    check(label + "_winding", not turned, "%d panel faces turned over" % len(turned))
            REPORT["facts"].setdefault("shape_spill", {})[label] = round(far, 5)
            evaluated.to_mesh_clear()
    # Exact counts at Variation 0, where the node's thresholds are fixed: the uneven taper's strips (0.625 to 1.375
    # m2) at 1 m and its unequal children at 0.59 m; the collapsed quad's triangles at 0.44 m (Codex round 3).
    for name, size, expected in (("uneven_taper", 1.0, 10), ("uneven_taper_reversed", 1.0, 10),
                                 ("uneven_taper", 0.59, 22), ("uneven_taper_reversed", 0.59, 22),
                                 ("collapsed_quad", 0.44, 22)):
        fresh()
        obj = polygon_object(name, flat[name], [[0, 1, 2, 3]])
        receipt = panels(obj, panel_size=size, variation=0.0, raise_chance=0.0, recess_chance=0.0,
                         greeble_chance=0.0)
        check("%s_%g_exact_panels" % (name, size), receipt["panels"] == expected <= receipt["estimate"],
              "%d panels, estimate %d (%d expected)" % (receipt["panels"], receipt["estimate"], expected))
    # The inset on single panels (Codex rounds 4 and 5): a wide gap on two skewed strips, a quad with a clipped
    # corner at the automatic gap, a rectangle whose gap passes its short side; every top stays on its face, faces
    # the face's way and tiles it with its ring.
    for name, ring, size, gap in (("skewed_wide_gap", [(0, 0, 0), (5, 0, 0), (7, 0, 0.5), (2, 0, 0.5)], 1.25, 0.125),
                                  ("clipped_corner", [(0.01, 0, 0), (1, 0, 0), (0, 0, 1), (0, 0, 0.01)], 1.0, 0.0),
                                  ("narrow_rectangle", [(0, 0, 0), (1.5, 0, 0), (1.5, 0, 1), (0, 0, 1)], 2.0, 0.6),
                                  ("skewed_sliver", [(0, 0, 0), (0.001, 0, 0), (0.161, 0, 2048), (0.16, 0, 2048)],
                                   1.0, 0.0004),
                                  # A turned 1.5 x 1 rectangle 64 m out, as Apply Location leaves it (Codex round 7).
                                  ("rotated_rectangle_far", [(64, 0, 0), (65.2, 0, 0.9), (64.6, 0, 1.7),
                                                             (63.4, 0, 0.8)], 2.0, 0.6)):
        fresh()
        obj = polygon_object(name, ring, [[0, 1, 2, 3]])
        source = [Vector(v) for v in ring]
        facing, area = obj.data.polygons[0].normal.copy(), obj.data.polygons[0].area
        panels(obj, panel_size=size, variation=0.0, gap=gap, depth=0.01, raise_chance=0.0, recess_chance=0.0,
               greeble_chance=0.0)
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        far = farthest(source, [v.co for v in mesh.vertices])
        turned = sum(1 for poly in mesh.polygons if poly.area > 1e-9 and poly.normal.dot(facing) <= 0.0)
        covered = sum(poly.area for poly in mesh.polygons)
        evaluated.to_mesh_clear()
        check(name + "_inset_holds", far <= 1e-4 and not turned and abs(covered - area) <= 1e-3 * area,
              "farthest %.5f m, %d turned over, cover %.5f of %.5f m2" % (far, turned, covered, area))
        if name in ("narrow_rectangle", "rotated_rectangle_far"):   # Two-axis inset: 1.5 x 0.2 and 1 x 0.05 floors.
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            roles = np.zeros(len(mesh.polygons), dtype=np.int32)
            mesh.attributes[detail_spec.ROLE_ATTRIBUTE].data.foreach_get("value", roles)
            top = [mesh.vertices[i].co for poly in mesh.polygons if roles[poly.index] == detail_spec.ROLES["top"]
                   for i in poly.vertices]
            axes = (Vector(ring[1]) - Vector(ring[0])).normalized(), (Vector(ring[3]) - Vector(ring[0])).normalized()
            size = tuple(round(max(v.dot(a) for v in top) - min(v.dot(a) for v in top), 4) for a in axes)
            evaluated.to_mesh_clear()
            check(name + "_two_axis_top", size == (0.3, 0.05), "top %r, expected (0.3, 0.05)" % (size,))


def mixed():
    """The estimate on a mixed mesh: chosen long quads cut along either edge pair, a concave quad and an n-gon, beside
    2,000 unchosen 64:1 quads whose strips alone would pass the limit (never laid out: the estimate covers the panels
    made); choosing those 2,000 is refused before anything changes."""
    fresh()
    verts, faces = [], []

    def ring(points, start=0):
        base = len(verts)
        verts.extend(points)
        order = [base + k for k in range(len(points))]
        faces.append(order[start:] + order[:start])
    ring([(0, 0, 0), (4, 0, 0), (4, 0.5, 0), (0, 0.5, 0)])
    ring([(0, 1, 0), (4, 1, 0), (4, 1.5, 0), (0, 1.5, 0)], start=1)
    ring([(0, 2, 0), (8, 2, 0), (6, 2.025, 0), (0, 3, 0)])
    ring([(0, 4, 0), (4, 4, 0), (4, 4.8, 0), (2, 5.4, 0), (0, 4.8, 0)])
    for k in range(2000):
        ring([(10, 0.2 * k, 0), (16.4, 0.2 * k, 0), (16.4, 0.2 * k + 0.1, 0), (10, 0.2 * k + 0.1, 0)])
    obj = polygon_object("Mixed", verts, faces)
    for poly in obj.data.polygons:
        poly.select = poly.index < 4
    receipt = panels(obj, faces="SELECTED", panel_size=0.3, variation=0.5, greeble_chance=0.0, seed=2)
    check("mixed_estimate_covers", receipt["chosen_faces"] == 4 and receipt["estimate"] >= receipt["panels"] > 0,
          "chosen %d, estimate %d, panels %d" % (receipt["chosen_faces"], receipt["estimate"], receipt["panels"]))
    while obj.modifiers:
        obj.modifiers.remove(obj.modifiers[0])
    for poly in obj.data.polygons:
        poly.select = poly.index >= 4
    try:
        detail_ui.apply_panels(bpy.context, obj, {"faces": "SELECTED", "panel_size": 10.0})
        check("mixed_strips_refused", False, "no refusal")
    except detail_spec.DetailError as error:
        check("mixed_strips_refused", error.code == "LIMIT_EXCEEDED" and not obj.modifiers
              and error.details.get("reason") == "too_many_panels", str(error))
    # The same refusal, and an exact count, on a mirrored object (scale X -1, not applied; Codex round 8): mirroring
    # turns the corners' winding, never their convexity.
    obj.scale.x = -1.0
    bpy.context.view_layer.update()
    try:
        detail_ui.apply_panels(bpy.context, obj, {"faces": "SELECTED", "panel_size": 10.0})
        check("mirrored_strips_refused", False, "no refusal")
    except detail_spec.DetailError as error:
        check("mirrored_strips_refused", error.code == "LIMIT_EXCEEDED" and not obj.modifiers
              and error.details.get("reason") == "too_many_panels", str(error))
    # Seventeen concave corner trims at a small panel size (Codex round 9): counted on the split Blender draws them
    # with (the node's too), never the outer one, so Add makes them instead of refusing.
    fresh()
    verts, faces = [], []
    for k in range(17):
        base = len(verts)
        verts.extend([(3 * k, 0, 0), (3 * k + 2, 0, 0), (3 * k + 0.018, 0, 0.018), (3 * k, 0, 2)])
        faces.append([base, base + 1, base + 2, base + 3])
    obj = polygon_object("Trims", verts, faces)
    try:
        receipt = panels(obj, panel_size=0.049, variation=0.5, greeble_chance=0.0)
        check("concave_trims_added", not receipt.get("capped") and receipt["estimate"] >= receipt["panels"] > 0,
              "estimate %d, panels %d, capped %s" % (receipt["estimate"], receipt["panels"], receipt.get("capped")))
    except detail_spec.DetailError as error:
        check("concave_trims_added", False, "refused: %s" % error)
    # The same trims with the notch pulled out of plane, folded on 1-3 (Codex round 10): the node splits them as Blender
    # draws them and the estimate counts that split, so Add makes them uncapped.
    fresh()
    verts, faces = [], []
    for k in range(17):
        base = len(verts)
        verts.extend([(2 * k, 0, 0), (2 * k + 0.02, 0.5, 0.125), (2 * k + 1, 0, 0), (2 * k, 1, 0)])
        faces.append([base, base + 1, base + 2, base + 3])
    obj = polygon_object("Folded", verts, faces)
    try:   # The drawn split makes about 65,000 panels: under the limit, so Add must make them uncapped.
        receipt = panels(obj, panel_size=0.0125, variation=0.0, greeble_chance=0.0)
        check("folded_trims_counted", not receipt.get("capped") and receipt["estimate"] >= receipt["panels"],
              "estimate %d, panels %d, capped %s" % (receipt["estimate"], receipt["panels"], receipt.get("capped")))
    except detail_spec.DetailError as error:
        check("folded_trims_counted", False, "refused: %s" % error)
    # Trims pulled out of plane on an object scaled (1, 1, 0.5), scale not applied (Codex rounds 11 to 14, audit
    # 2026-12-03): both are bent in the panels' frame, so they split as Blender draws them; the node and the estimate
    # read the same, so counts are exact at Variation 0 and the flat panels lie on the drawn triangles.
    trims = (("scaled_fold", [(0, 0, 0), (0.25, 0.25, 0.25), (1, 0, 0), (0, 1, -2)], 0.5, 4),
             ("scaled_long_trim", [(0, 0, 0), (3, 0.25, 0.25), (4, 0, 0), (0, 1, -2)], 4.0, 2))
    for name, ring, size, expected in trims:
        fresh()
        obj = polygon_object(name, ring, [[0, 1, 2, 3]])
        obj.scale = (1.0, 1.0, 0.5)
        bpy.context.view_layer.update()
        source = BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
        a, b, c, d = (Vector(v) for v in ring)
        warp = ((a + c) - (b + d)).length / 2.0   # The distance between its diagonals' midpoints (object space).
        receipt = panels(obj, panel_size=size, variation=0.0, raise_chance=0.0, recess_chance=0.0,
                         greeble_chance=0.0)
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        far = farthest(source, [v.co for v in evaluated.to_mesh().vertices])
        evaluated.to_mesh_clear()
        check(name + "_exact", receipt["panels"] == receipt["estimate"]
              and (expected is None or receipt["panels"] == expected) and not receipt.get("capped")
              and far <= 1e-4, "%d panels, estimate %d (expected %s), farthest %.4f object units (warp %.4f)"
              % (receipt["panels"], receipt["estimate"], expected, far, warp))
    # A straight-corner quad on a turned object (Codex round 15): float rounding at the straight corner never reads as
    # a turn, so the node and the estimate both triangulate it and agree exactly.
    fresh()
    obj = polygon_object("TurnedStraight", [(0, 0, 0), (1, 0, 0), (3, 0, 0), (0, 1, 0)], [[0, 1, 2, 3]])
    obj.rotation_euler = (0.0, 0.0, math.atan2(4.0, 3.0))
    bpy.context.view_layer.update()
    receipt = panels(obj, panel_size=0.74, variation=0.0, raise_chance=0.0, recess_chance=0.0, greeble_chance=0.0)
    check("turned_straight_corner_exact", receipt["panels"] == receipt["estimate"] == 4 and not receipt.get("capped"),
          "%d panels, estimate %d (4: its two triangles)" % (receipt["panels"], receipt["estimate"]))
    # A twisted rectangle (opposite corners lifted, Codex round 16): its projected outline looks square, but it is no
    # rectangle, so its inset and greebles stay inside it.
    fresh()
    obj = polygon_object("Twisted", [(0, 0, 1), (1, 0, -1), (1, 2, 1), (0, 2, -1)], [[0, 1, 2, 3]])
    receipt = panels(obj, panel_size=3.0, variation=0.0, gap=0.1, raise_chance=0.0, recess_chance=0.0,
                     greeble_chance=1.0, greeble_size=[0.95, 0.95])
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    out = max(max(abs(v.co.x - 0.5) - 0.5, abs(v.co.y - 1.0) - 1.0) for v in evaluated.to_mesh().vertices)
    evaluated.to_mesh_clear()
    check("twisted_quad_inside", out <= 1e-4 and receipt["greebles"] == 1,
          "%.4f m past the face's 1 x 2 m outline, %d greebles (1 asked)" % (out, receipt["greebles"]))
    # A straight corner beside a short edge on an object scaled X 3, 64 m out (Codex round 17): the edges are
    # subtracted before the frame, so the corner stays straight, the quad is triangulated and both paths agree.
    fresh()
    d = 125.0 / 131072.0
    obj = polygon_object("ShortEdge", [(64, 0, 0), (64 + d, d, 0), (65, 1, 0), (64, 1, 0)], [[0, 1, 2, 3]])
    obj.scale = (3.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    receipt = panels(obj, panel_size=2.0, variation=0.0, raise_chance=0.0, recess_chance=0.0, greeble_chance=0.0)
    check("short_edge_straight_corner", receipt["panels"] == receipt["estimate"] == 2 and not receipt.get("capped"),
          "%d panels, estimate %d (2: its two triangles)" % (receipt["panels"], receipt["estimate"]))
    # The same quad on an object moved 2^40 m out (Codex round 19): the estimate reads it in the frame without the
    # translation, so the short edge keeps its precision there too, and the bounds stay in world space.
    obj.location.x = 2.0 ** 40
    bpy.context.view_layer.update()
    while obj.modifiers:
        obj.modifiers.remove(obj.modifiers[0])
    receipt = panels(obj, panel_size=2.0, variation=0.0, raise_chance=0.0, recess_chance=0.0, greeble_chance=0.0)
    check("short_edge_far_from_origin", receipt["estimate"] == 2 and receipt["bounds"][0][0] > 2.0 ** 39,
          "estimate %d (2), bounds from x %.6g" % (receipt["estimate"], receipt["bounds"][0][0]))
    fresh()
    obj = polygon_object("Mirrored", [(0, 0, 0), (0.8, 0, 0), (0.8, 0, 0.1), (0, 0, 0.1)], [[0, 1, 2, 3]])
    obj.scale.x = -1.0
    bpy.context.view_layer.update()
    receipt = panels(obj, panel_size=0.3, variation=0.0, raise_chance=0.0, recess_chance=0.0, greeble_chance=0.0)
    check("mirrored_exact_panels", receipt["panels"] == 8 <= receipt["estimate"],
          "%d panels, estimate %d (8 strips)" % (receipt["panels"], receipt["estimate"]))


def degenerate():
    """Degenerate faces, scale-free (detail_quads.degenerate: area at most detail_spec.DEGENERATE x perimeter
    squared): a triangle with three collinear corners at a metre and at ten kilometres, and a sliver whose height is
    below that, all raised and greebled as hard as the settings allow, never leave their line or plane; a valid 10
    micrometre square (its top 0.5 micrometre across after the gap) still rises, as a valid ten-kilometre square
    does."""
    def run(name, verts, size, **params):
        fresh()
        obj = polygon_object(name, verts, [list(range(len(verts)))])
        receipt = panels(obj, panel_size=size, variation=0.0, **params)
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [v.co.copy() for v in evaluated.to_mesh().vertices]
        evaluated.to_mesh_clear()
        return receipt, points
    hard = dict(raise_chance=1.0, recess_chance=0.0, greeble_chance=1.0)
    for scale in (1.0, 1e4):
        line = [(0, 0, 0), (scale, 0, 0), (2 * scale, 0, 0)]   # Three collinear corners along X.
        receipt, points = run("Collinear_%g" % scale, line, scale, depth=0.02 * scale, gap=0.01 * scale, **hard)
        off = max(max(abs(p.y), abs(p.z)) for p in points)
        check("collinear_%g_stays_on_its_line" % scale, off <= 1e-6 * scale and receipt["greebles"] == 0,
              "%.3g m off the line (%.3g allowed), %d greebles" % (off, 1e-6 * scale, receipt["greebles"]))
    sliver = [(0, 0, 0), (1, 0, 0), (0.5, 0, 1e-7)]   # Area / perimeter^2 = 1.25e-8: under DEGENERATE.
    receipt, points = run("Sliver", sliver, 1.0, depth=0.02, gap=0.001, **hard)
    off = max(abs(p.y) for p in points)
    check("sliver_stays_in_its_plane", off <= 1e-6 and receipt["greebles"] == 0,
          "%.3g m out of its plane, %d greebles" % (off, receipt["greebles"]))
    # A tiny upright triangle 12 m out (Codex round 20): its inset top's legs are one float step, so Blender's normal
    # rounds to nothing and falls back to +Z; it must not recess along that, in its own plane (it moves only along Y).
    u = 2.0 ** -20
    a = 12.0 + 2 * u
    receipt, points = run("FarTiny", [(a, 0, a), (a + 18 * u, 0, a), (a, 0, a + 18 * u)], 0.01, gap=0.001, depth=0.03,
                          raise_chance=0.0, recess_chance=1.0, bevel=0.0, greeble_chance=0.0)
    lateral = max(max(a - p.x, p.x - (a + 18 * u), a - p.z, p.z - (a + 18 * u)) for p in points)
    check("far_tiny_triangle_moves_along_its_normal", lateral <= 1e-6,
          "%.3g m past its outline in its own plane" % lateral)
    receipt, _points = run("FarTinyGreebled", [(a, 0, a), (a + 18 * u, 0, a), (a, 0, a + 18 * u)], 0.01, gap=0.001,
                          depth=0.03, raise_chance=1.0, recess_chance=0.0, bevel=0.5, greeble_chance=1.0)
    check("far_tiny_triangle_stays_flat", receipt["greebles"] == 0 and receipt["roles"]["wall"] == 0,
          "%d greebles, %d wall faces (none: its top's normal is untrusted)" % (receipt["greebles"],
                                                                                 receipt["roles"]["wall"]))
    # Custom shading normals above the panels (Set Mesh Normal, Free, per face, tilted 45 degrees; Codex round 21):
    # panels rise along the face's geometric normal, never the shading one, so they stay inside the outline.
    fresh()
    ring = [(-0.1, 0, 0), (0.1, 0, 0), (0.08, 0.1, 0), (-0.08, 0.1, 0)]
    obj = polygon_object("CustomNormals", ring, [[0, 1, 2, 3]])
    group = bpy.data.node_groups.new("Custom normals", "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    setter = group.nodes.new("GeometryNodeSetMeshNormal")
    setter.mode, setter.domain = "FREE", "FACE"
    setter.inputs["Custom Normal"].default_value = (0.70710678, 0.0, 0.70710678)
    group.links.new(group.nodes.new("NodeGroupInput").outputs[0], setter.inputs["Mesh"])
    group.links.new(setter.outputs[0], group.nodes.new("NodeGroupOutput").inputs[0])
    obj.modifiers.new("Custom normals", "NODES").node_group = group
    receipt = panels(obj, panel_size=0.3, variation=0.0, gap=0.002, depth=0.03, raise_chance=1.0, recess_chance=0.0,
                     bevel=0.0, greeble_chance=0.0)
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    outline = [Vector(v) for v in ring]
    mesh = evaluated.to_mesh()
    lateral = max(off_polygon(outline, v.co, lateral_only=True) for v in mesh.vertices)
    rise = max(v.co.z for v in mesh.vertices)
    evaluated.to_mesh_clear()
    check("custom_normals_rise_straight", lateral <= 1e-4 and rise >= 0.35 * 0.03 * 0.99,
          "%.4f m past the outline, rises %.4f m (at least 35%% of 0.03)" % (lateral, rise))
    # Top Faces (FACING up, 30 degrees) under the same 45-degree custom normals (Codex round 22): the node chooses
    # faces by their geometric normal, as the estimate does, so the face is chosen and both count the same panels.
    while obj.modifiers[-1].name != "Custom normals":
        obj.modifiers.remove(obj.modifiers[-1])
    obj.name = "CustomNormalsFacing"   # Its own agent-check report key (panels() keys them by object name).
    receipt = panels(obj, faces="FACING", direction=[0.0, 0.0, 1.0], angle=30.0, panel_size=0.3, variation=0.0,
                     greeble_chance=0.0)
    check("custom_normals_facing_chosen", receipt["chosen_faces"] == 1 and receipt["panels"] == receipt["estimate"]
          and receipt["panels"] > 0, "chosen %d, panels %d, estimate %d" % (receipt["chosen_faces"],
                                                                            receipt["panels"], receipt["estimate"]))
    # Valid squares at both ends of the scale still rise: 10 micrometres with a gap that leaves a 0.5 micrometre top,
    # and 10 km at the operator's limits (panel size 10 km, gap and depth 1 km).
    for side, size, gap, depth in ((1e-5, 2e-5, 0.4995e-5, 1e-6), (1e4, 1e4, 1e3, 1e3)):
        square = [(0, 0, 0), (side, 0, 0), (side, 0, side), (0, 0, side)]
        receipt, points = run("Square_%g" % side, square, size, depth=depth, gap=gap,
                              raise_chance=1.0, recess_chance=0.0, greeble_chance=0.0)
        rise = max(abs(p.y) for p in points)
        check("square_%g_rises" % side, rise >= 0.35 * depth * 0.99, "rises %.3g of a %.3g depth" % (rise, depth))


def film():
    """The report's case (release film, 2026-12-03): a long low box, its top 0.93 x 0.86 of its base, the sides and
    top panelled with the film's settings; nothing may stand beyond the box's own height by more than the depth's
    reach (df60630 reached Z +-0.57 m on this +-0.27 m box)."""
    fresh()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj = bpy.context.active_object
    for v in obj.data.vertices:
        top = v.co.z > 0
        v.co.x *= 1.32 * (0.93 if top else 1.0)
        v.co.y *= 0.76 * (0.86 if top else 1.0)
        v.co.z *= 0.27
    for poly in obj.data.polygons:
        poly.select = abs(poly.normal.y) > 0.9 or poly.normal.z > 0.97
    receipt = panels(obj, faces="SELECTED", panel_size=0.24, variation=0.5, gap=0.006, depth=0.006,
                     raise_chance=0.0, recess_chance=0.55, bevel=0.3, greeble_chance=0.06, seed=47)
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    height = max(abs(v.co.z) for v in mesh.vertices)
    evaluated.to_mesh_clear()
    reach = detail_ops.DEPTH_REACH * receipt["depth"] + 1e-4
    check("film_tapered_box_height", height <= 0.27 + reach, "detail reaches |Z| %.4f m on a 0.27 m box" % height)


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (shapes, mixed, degenerate, film):
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                check("phase_" + phase.__name__, False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "detail-shapes.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_SHAPES", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
