# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's foliage paint brush on terrains it was never developed on (doc/angelo/scatter.rst, "Paint").

Held out from the brush's development: rough ground (several overlapping waves), a canyon whose 65-degree walls a
slope limit keeps clear, and a turned, scaled and moved slab partly under a floating plank. Each is checked by
properties of the terrain itself, never by counts tuned to it: every painted point lies on a surface under the stroke
and within the brush of its path, faces within the slope limit there, keeps the layer's spacing, and is instanced in
its layer; Erase leaves none of its layer inside the brush. Through ``angelo.scatter_paint`` by program, rays down.
Writes scatter-paint-terrains.json under ANGELO_QA_DIR.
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
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from angelo_agent import scatter_nodes, scatter_ops, scatter_spec, scatter_system  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-paint-terrains"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
ON_SURFACE = 2e-3   # Scene units: a hit's float error, far below any instance.


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def grid(name, size, cuts, height):
    """A ``size`` m square grid of ``cuts`` x ``cuts`` faces, each vertex raised to ``height(x, y)``."""
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts, y_subdivisions=cuts, size=size)
    ground = bpy.context.active_object
    ground.name = name
    for vertex in ground.data.vertices:
        vertex.co.z = height(vertex.co.x, vertex.co.y)
    return ground


def assets():
    found = []
    for name, size, z in (("Tuft", 0.5, -50.0), ("Pebble", 0.3, -60.0)):
        bpy.ops.mesh.primitive_ico_sphere_add(radius=size / 2.0, location=(0.0, 0.0, z))
        bpy.context.active_object.name = name
        found.append(bpy.context.active_object)
    return found


def system(surface, tuft, pebble):
    layers = scatter_spec.check_layers([
        {"name": "Tufts", "assets": [{"object": "Tuft"}], "density": 2.0, "seed": 4,
         "transform": {"align": 1.0, "scale": [0.8, 1.2]}},
        {"name": "Pebbles", "assets": [{"object": "Pebble"}], "density": 1.0, "seed": 9}])
    made, radii = scatter_system.create(bpy.context, surface, layers, [[tuft], [pebble]])
    scatter_system.set_inputs(made, {"Density Scale": 0.0})   # Painted instances only.
    return made, radii


def paint(made, path, **options):
    options.setdefault("strength", 1.0)
    result = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path=json.dumps(path), **options)
    return json.loads(made["angelo_scatter_paint"]) if result == {"FINISHED"} else None


def painted(made):
    count = len(made.data.vertices)
    co = np.zeros(count * 3)
    made.data.vertices.foreach_get("co", co)
    layer = np.zeros(count, dtype=np.int32)
    if count:
        made.data.attributes[scatter_nodes.LAYER_ATTRIBUTE].data.foreach_get("value", layer)
    world = (np.c_[co.reshape(-1, 3), np.ones(count)] @ np.array(made.matrix_world).T)[:, :3]
    return world, layer


def surfaces_tree(objects):
    """One BVH of ``objects`` in world space (each evaluated, with its transform), from Blender's own triangles: a
    non-planar quad split along the other diagonal would sit centimetres off the surface the brush hit."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    verts, tris = [], []
    for obj in objects:
        mesh = obj.evaluated_get(depsgraph).to_mesh()
        mesh.calc_loop_triangles()
        base = len(verts)
        verts += [obj.matrix_world @ v.co for v in mesh.vertices]
        tris += [[base + i for i in tri.vertices] for tri in mesh.loop_triangles]
        obj.evaluated_get(depsgraph).to_mesh_clear()
    return BVHTree.FromPolygons(verts, tris)


def footprint(points, path, radius):
    """The largest plan distance of ``points`` from the polyline ``path``, in radii (rays fall straight down)."""
    plan = points[:, :2]
    path = np.asarray(path, dtype=np.float64)[:, :2]
    nearest = np.full(len(plan), np.inf)
    for a, b in (zip(path[:-1], path[1:]) if len(path) > 1 else [(path[0], path[0])]):
        ab = b - a
        t = np.clip(((plan - a) @ ab) / max(float(ab @ ab), 1e-12), 0.0, 1.0)
        nearest = np.minimum(nearest, np.linalg.norm(plan - (a + np.outer(t, ab)), axis=1))
    return float(nearest.max() / radius) if len(plan) else 0.0


def instanced(made, got):
    """Whether every stored painted point has an evaluated instance at its own system-space position and layer,
    with no missing or mis-layered instances (review r3 SHOULD 6; procedural Density Scale is 0)."""
    count = len(made.data.vertices)
    if not count or got["instances"] != count:
        return False
    co = np.zeros(count * 3)
    made.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    layer = np.zeros(count, dtype=np.int32)
    made.data.attributes[scatter_nodes.LAYER_ATTRIBUTE].data.foreach_get("value", layer)
    for point, own in zip(co, layer):
        near = np.linalg.norm(got["positions"] - point, axis=1) < 1e-4
        if not (near & (got["layer"] == own)).any():
            return False
    return True


def surface_checks(tag, made, radii, tree, path, radius, slope_max=180.0):
    """The checks every terrain shares, read from the terrain: on a surface, inside the brush, within the slope
    limit, spaced, instanced."""
    points, layer = painted(made)
    gaps, angles = [], []
    for point in points:
        location, normal, _index, distance = tree.find_nearest(Vector(point))
        gaps.append(distance if location is not None else math.inf)
        angles.append(math.degrees(Vector(normal).angle(Vector((0.0, 0.0, 1.0)))) if location is not None else 180.0)
    gaps, angles = np.array(gaps), np.array(angles)
    # Faces point up or down with the mesh's winding; the slope is from horizontal either way.
    angles = np.minimum(angles, 180.0 - angles)
    bpy.context.view_layer.update()
    got = scatter_system.facts(made, bpy.context.evaluated_depsgraph_get())
    ratio = scatter_system.min_spacing(got["positions"], got["layer"], radii)
    reach = footprint(points, path, radius)
    REPORT["facts"][tag] = {"points": len(points), "per_layer": np.bincount(layer, minlength=2).tolist(),
                            "worst_gap": float(gaps.max()) if len(gaps) else 0.0,
                            "steepest": float(angles.max()) if len(angles) else 0.0,
                            "spacing_ratio": round(float(ratio), 4), "reach_radii": round(reach, 4)}
    check(tag + "_paints", len(points) > 0, "%d points" % len(points))
    check(tag + "_on_a_surface", len(points) and gaps.max() < ON_SURFACE, "worst %.2e" % (gaps.max() if len(gaps) else 0))
    check(tag + "_inside_the_brush", reach <= 1.0 + 1e-3, "%.4f radii" % reach)
    check(tag + "_within_the_slope_limit", not len(angles) or angles.max() <= slope_max + 0.5,
          "steepest %.2f" % (angles.max() if len(angles) else 0))
    check(tag + "_spaced", ratio >= 1.0 - scatter_ops.SPACING_TOLERANCE, round(float(ratio), 4))
    check(tag + "_instanced", instanced(made, got), "%d points, %d instances" % (len(points), got["instances"]))
    return points, layer


def erase_check(tag, made, tree, path, radius, layer_name):
    """Erase measures from each dab's hit on the surface (in 3D, as the brush does): none of the layer's points
    within 0.95 radii of a dab's centre is left, while its points outside 1.05 radii and every other layer's
    points survive untouched (review r3 SHOULD 6)."""
    from angelo_agent import scatter_paint
    before_points, before_layer = painted(made)
    index = [entry["name"] for entry in scatter_system._layers(made)].index(layer_name)
    before_own = before_points[before_layer == index]
    before_other = before_points[before_layer != index]
    centres = []
    for centre in scatter_paint.dab_centres(np.asarray(path, dtype=np.float64), radius):
        hit, _normal, _index, _distance = tree.ray_cast(Vector(centre), Vector((0.0, 0.0, -1.0)))
        if hit is not None:
            centres.append(tuple(hit))
    centres = np.array(centres)
    dists = np.array([float(np.linalg.norm(centres - p, axis=1).min()) for p in before_own]) \
        if len(before_own) and len(centres) else np.zeros(0)
    inside_before = before_own[dists < 0.95 * radius]
    outside_before = before_own[dists > 1.05 * radius]
    receipt = paint(made, path, mode="ERASE", radius=radius, hardness=1.0, layer=layer_name)
    after_points, after_layer = painted(made)
    after_own = after_points[after_layer == index]
    after_other = after_points[after_layer != index]
    left = int(sum((np.linalg.norm(centres - p, axis=1) < 0.95 * radius).any() for p in after_own))
    outside_kept = len(outside_before) > 0 and all(
        (np.linalg.norm(after_own - p, axis=1) < 1e-4).any() for p in outside_before)
    other_kept = len(before_other) > 0 and len(after_other) == len(before_other) and all(
        (np.linalg.norm(after_other - p, axis=1) < 1e-4).any() for p in before_other)
    check(tag + "_erase_clears_its_layer_inside_the_brush", receipt is not None and len(inside_before) > 0
          and receipt["removed"] >= len(inside_before) and len(centres) and left == 0,
          "%s removed (had %d inside), %d left inside" % (receipt and receipt["removed"], len(inside_before), left))
    check(tag + "_erase_keeps_other_layer_and_outside_points",
          outside_kept and other_kept and len(after_own) == len(before_own) - (receipt["removed"] if receipt else 0),
          "outside %d kept=%s, other %d->%d kept=%s" % (
              len(outside_before), outside_kept, len(before_other), len(after_other), other_kept))


def rough_ground():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ground = grid("Rough", 40.0, 160, lambda x, y: 2.0 * math.sin(0.31 * x) * math.cos(0.23 * y)
                  + 0.7 * math.sin(1.1 * x + 0.4) * math.sin(0.9 * y) + 0.25 * math.sin(3.7 * x) * math.cos(2.9 * y))
    made, radii = system(ground, *assets())
    path = [[-14.0, -6.0, 30.0], [-2.0, 4.0, 30.0], [10.0, -3.0, 30.0], [15.0, 8.0, 30.0]]
    paint(made, path, radius=2.5, seed=21)
    paint(made, path, radius=2.5, seed=22, layer="Pebbles")
    tree = surfaces_tree([ground])
    surface_checks("rough", made, radii, tree, path, 2.5)
    erase_check("rough", made, tree, path[:2], 2.0, "Tufts")


def canyon():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    steep = math.tan(math.radians(65.0))
    ground = grid("Canyon", 30.0, 240, lambda x, y: min(max(abs(x) - 3.0, 0.0), 5.0) * steep)
    made, radii = system(ground, *assets())
    path = [[-13.0, -2.0, 40.0], [13.0, -2.0, 40.0], [13.0, 2.0, 40.0], [-13.0, 2.0, 40.0]]
    paint(made, path, radius=2.0, seed=31, slope_max=30.0)
    points, _layer = surface_checks("canyon", made, radii, surfaces_tree([ground]), path, 2.0, slope_max=30.0)
    walls = ((np.abs(points[:, 0]) > 3.05) & (np.abs(points[:, 0]) < 7.95)).sum()
    floor = (np.abs(points[:, 0]) < 2.95).sum()
    check("canyon_walls_stay_clear_and_the_floor_is_painted", walls == 0 and floor > 0,
          "%d on the walls, %d on the floor" % (walls, floor))


def slab_under_a_plank():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ground = grid("Slab", 24.0, 48, lambda x, y: 0.0)
    ground.matrix_world = Matrix.Translation((5.0, -3.0, 2.0)) @ Matrix.Rotation(math.radians(12.0), 4, "Y") \
        @ Matrix.Rotation(0.6, 4, "Z") @ Matrix.Scale(1.5, 4)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(5.0, -3.0, 9.0))
    plank = bpy.context.active_object
    plank.name = "Plank"
    plank.scale = (3.0, 12.0, 0.2)
    bpy.context.view_layer.update()
    made, radii = system(ground, *assets())
    path = [[-6.0, -3.0, 40.0], [16.0, -3.0, 40.0]]
    paint(made, path, radius=2.0, seed=41)
    paint(made, path, radius=2.0, seed=42, layer="Pebbles")
    tree = surfaces_tree([ground, plank])
    points, _layer = surface_checks("slab", made, radii, tree, path, 2.0)
    # In plan, within the plank's 3 m width only its top is reached; clear of it, only the ground.
    under, clear = np.abs(points[:, 0] - 5.0) < 1.45, np.abs(points[:, 0] - 5.0) > 1.55
    on_plank = np.abs(points[:, 2] - 9.1) < ON_SURFACE
    check("slab_a_plank_over_the_ground_takes_the_stroke_there", under.any() and on_plank[under].all()
          and clear.any() and not on_plank[clear].any(), "%d under the plank, %d on it" % (under.sum(), on_plank.sum()))
    erase_check("slab", made, tree, [[-6.0, -3.0, 40.0], [1.0, -3.0, 40.0]], 2.0, "Tufts")


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_scatter_paint"):
            from angelo_agent import scatter_paint_ui, scatter_ui
            scatter_ui.register()   # The add-on is not enabled in a factory-startup background run.
            scatter_paint_ui.register()
        for name, scene in (("rough", rough_ground), ("canyon", canyon), ("slab", slab_under_a_plank)):
            REPORT["phase"] = name
            scene()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "scatter-paint-terrains.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_SCATTER_PAINT_TERRAINS", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
