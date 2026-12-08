# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers geometry, operator contracts, and timings in background Blender.

See doc/angelo/helpers.rst and test_blender_helpers_review.py. Writes helpers.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from array import array
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

from angelo_agent import helper_wheel_spec, helpers_ops, helpers_spec, wrapped_ops  # noqa: E402
from eval_helper_tasks import rest_contact  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-helpers"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "timings": {}}
TOL = 1e-4


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def ensure_enabled():
    if not hasattr(bpy.types, "ANGELO_OT_set_down"):
        import addon_utils
        addon_utils.enable("angelo_agent", default_set=True)


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ensure_enabled()
    return bpy.context.scene


def add(kind, name, location=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1), **options):
    getattr(bpy.ops.mesh, "primitive_%s_add" % kind)(location=location, rotation=rotation, **options)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    return obj


def select(objects, active=None):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active or objects[-1]


def world(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(depsgraph)
    mesh = owner.to_mesh()
    points = [owner.matrix_world @ v.co for v in mesh.vertices]
    mesh.calc_loop_triangles()
    tris = [tuple(t.vertices) for t in mesh.loop_triangles]
    owner.to_mesh_clear()
    return points, tris


def low_z(obj):
    return min(p.z for p in world(obj)[0])


def rests(mover, support, name):
    passed, detail = rest_contact(world(mover), world(support))
    check(name, passed, detail)


def run(op, **props):
    started = time.perf_counter()
    result = op("EXEC_DEFAULT", **props)
    return result, time.perf_counter() - started


def set_down():
    fresh()
    tank = add("cube", "Tank", (0, 0, 1), scale=(1.5, 0.9, 1))
    slug = add("cube", "Contained slug", (0.2, -0.1, 0.2015), scale=(0.1, 0.15, 0.2))
    passed, detail = rest_contact(world(slug), world(tank))
    check("contact_probe_rejects_a_solid_just_inside_the_underside", not passed and
          detail.get("contained") and detail["above"] == 0 and detail["below"] > 0, detail)

    fresh()
    cube = add("cube", "Tilted", (0.3, 0.2, 4), (0.5, 0.7, 0.2))
    select([cube])
    result, seconds = run(bpy.ops.angelo.set_down)
    check("tilted_cube_on_floor", result == {"FINISHED"} and abs(low_z(cube)) < TOL, "bottom %.6f" % low_z(cube))
    REPORT["timings"]["set_down_cube_s"] = seconds

    fresh()
    table = add("cube", "Table", (0, 0, 0.75), scale=(1, 0.6, 0.05))
    ball = add("uv_sphere", "Ball", (0.2, 0.1, 3), radius=0.3)
    select([ball])
    run(bpy.ops.angelo.set_down)
    rests(ball, table, "sphere_on_table")
    select([ball])
    run(bpy.ops.angelo.set_down, support="FLOOR")
    check("floor_goes_through", abs(low_z(ball)) < TOL, "bottom %.6f" % low_z(ball))

    fresh()
    ring = add("torus", "Ring", (0, 0, 0.3), major_radius=1.0, minor_radius=0.25)
    monkey = add("monkey", "Monkey", (0, 0, 3), (0.3, 0, 0), scale=(1.6, 1.6, 1.6))
    select([monkey])
    result, seconds = run(bpy.ops.angelo.set_down)
    rests(monkey, ring, "monkey_on_torus")
    REPORT["timings"]["set_down_monkey_on_torus_s"] = seconds

    fresh()
    slope = add("plane", "Slope", (0, 0, 0), (0, math.radians(20), 0), scale=(4, 4, 1))
    box = add("cube", "Box", (0.5, 0, 3), scale=(0.3, 0.3, 0.3))
    select([box])
    run(bpy.ops.angelo.set_down)
    rests(box, slope, "cube_on_slope")

    fresh()
    table = add("cube", "Table", (0, 0, 0.5), scale=(1, 1, 0.5))
    lower = add("cube", "Lower", (0, 0, 2), scale=(0.3, 0.3, 0.3))
    upper = add("cube", "Upper", (0.1, 0, 4), scale=(0.2, 0.2, 0.2))
    select([upper, lower])
    run(bpy.ops.angelo.set_down)
    rests(lower, table, "stack_lower_on_table")
    rests(upper, lower, "stack_upper_on_lower")

    fresh()
    sunk = add("cube", "Sunk", (0, 0, 0.3))
    select([sunk])
    run(bpy.ops.angelo.set_down)
    check("sunk_lifted_to_floor", abs(low_z(sunk)) < TOL, "bottom %.6f" % low_z(sunk))
    fresh()
    deck = add("cube", "Deck", (0, 0, 0.5), scale=(2, 2, 0.5))
    crate = add("cube", "Crate", (0.4, 0, 0.9), scale=(0.3, 0.3, 0.3))   # Its bottom 0.4 m into the deck.
    select([crate])
    run(bpy.ops.angelo.set_down)
    rests(crate, deck, "sunk_lifted_out_of_support")

    fresh()
    ground = add("plane", "Ground", (0, 0, -1), scale=(3, 3, 1))
    rock = add("ico_sphere", "Rock", (0, 0, 2), radius=0.4)
    select([rock])
    run(bpy.ops.angelo.set_down)
    rests(rock, ground, "ground_below_zero_wins_over_floor")

    fresh()
    stem = add("cylinder", "Stem", (0, 0, 3), scale=(0.2, 0.2, 0.2))
    array = stem.modifiers.new("Array", "ARRAY")
    array.relative_offset_displace = (0, 0, -1)
    array.count = 4
    select([stem])
    run(bpy.ops.angelo.set_down)
    check("modifier_result_counts", abs(low_z(stem)) < TOL, "bottom %.6f" % low_z(stem))

    fresh()
    body = add("cube", "Body", (0, 0, 3), scale=(0.5, 0.5, 0.5))
    hat = add("cone", "Hat", (0, 0, 4))
    hat.parent = body
    hat.matrix_parent_inverse = body.matrix_world.inverted()
    select([body, hat], body)
    gap = hat.matrix_world.translation.z - body.matrix_world.translation.z
    run(bpy.ops.angelo.set_down)
    check("parent_moves_child_with_it", abs(low_z(body)) < TOL and
          abs(hat.matrix_world.translation.z - body.matrix_world.translation.z - gap) < TOL,
          "body bottom %.6f" % low_z(body))

    fresh()
    shelf = add("cube", "Shelf", (0, 0, 1), scale=(1, 1, 0.05))
    shelf.hide_set(True)
    vase = add("cylinder", "Vase", (0, 0, 3), scale=(0.2, 0.2, 0.4))
    select([vase])
    run(bpy.ops.angelo.set_down)
    check("hidden_holds_nothing_up", abs(low_z(vase)) < TOL, "bottom %.6f" % low_z(vase))

    fresh()
    terrain = add("grid", "Terrain", x_subdivisions=400, y_subdivisions=400, size=20)
    displace = terrain.modifiers.new("Displace", "DISPLACE")
    displace.texture = bpy.data.textures.new("Noise", "CLOUDS")
    displace.strength = 0.5
    dense = add("uv_sphere", "Dense", (1, 1, 5), segments=256, ring_count=128)
    select([dense])
    _result, seconds = run(bpy.ops.angelo.set_down)
    REPORT["timings"]["set_down_33k_on_160k_s"] = seconds
    rests(dense, terrain, "dense_sphere_on_displaced_terrain")


def place_origin():
    fresh()
    parent = add("cube", "Parent", (1, 2, 3), (0.4, 0.2, 0.9), scale=(1, 2, 0.5))
    child = add("cone", "Child", (2, 2, 5))
    child.parent = parent
    child.matrix_parent_inverse = parent.matrix_world.inverted()
    before_points = world(parent)[0]
    child_before = child.matrix_world.copy()
    select([parent])
    run(bpy.ops.angelo.place_origin, where="BOTTOM")
    after_points = world(parent)[0]
    moved = max((a - b).length for a, b in zip(before_points, after_points))
    origin = parent.matrix_world.translation
    xs, ys = [p.x for p in after_points], [p.y for p in after_points]
    check("origin_bottom_keeps_geometry", moved < TOL and abs(origin.z - min(p.z for p in after_points)) < TOL
          and abs(origin.x - (min(xs) + max(xs)) / 2) < TOL and abs(origin.y - (min(ys) + max(ys)) / 2) < TOL,
          "geometry moved %.2e" % moved)
    check("origin_keeps_children", max(abs(a - b) for ra, rb in zip(child.matrix_world, child_before)
                                       for a, b in zip(ra, rb)) < TOL)

    nested = add("cube", "Nested", (0, 0, 0))
    nested.parent = parent
    nested.matrix_parent_inverse = parent.matrix_world.inverted()
    nested.location = (0.5, 0.2, 0.1)
    bpy.context.view_layer.update()
    points = world(nested)[0]
    select([nested])
    run(bpy.ops.angelo.place_origin, where="CURSOR")
    check("origin_on_a_parented_object", max((a - b).length for a, b in zip(points, world(nested)[0])) < TOL
          and nested.matrix_world.translation.length < TOL)

    edited = add("cube", "Edited", (0, 5, 0))
    select([edited])
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(edited.data)
    for v in bm.verts:
        v.select_set(v.co.z > 0 and v.co.x > 0)
    bm.select_flush_mode()
    bmesh.update_edit_mesh(edited.data)
    run(bpy.ops.angelo.place_origin, where="SELECTION")
    bpy.ops.object.mode_set(mode="OBJECT")
    check("origin_at_edit_selection", (edited.matrix_world.translation - Vector((1, 5, 1))).length < TOL,
          str(tuple(edited.matrix_world.translation)))


def line_up_and_distribute():
    fresh()
    target = add("cube", "Target", (0, 0, 1), scale=(1, 1, 1))
    small = add("uv_sphere", "Small", (3, 2, 5), radius=0.3)
    flat = add("cylinder", "Flat", (-3, 1, 2), scale=(0.5, 0.5, 0.1))
    select([small, flat, target], target)
    run(bpy.ops.angelo.line_up, axis_x=True, axis_y=True, axis_z=False)
    centres = [(sum(p.x for p in world(o)[0]) / len(world(o)[0])) for o in (small, flat)]
    check("line_up_centres_xy", all(abs(c) < 1e-3 for c in centres), str(centres))
    select([small, target], target)
    run(bpy.ops.angelo.line_up, axis_x=False, axis_y=False, axis_z=True, anchor="MIN", anchor_to="MAX")
    rests(small, target, "put_on_top")
    small.rotation_euler = (0.3, 0.2, 0.1)
    target.rotation_euler = (0, 0, 0.8)
    bpy.context.view_layer.update()
    select([small, target], target)
    run(bpy.ops.angelo.line_up, axis_x=False, axis_y=False, axis_z=False, rotation=True)
    difference = small.matrix_world.to_quaternion().rotation_difference(target.matrix_world.to_quaternion()).angle
    check("match_rotation", difference < 1e-4, "%.2e rad" % difference)
    bpy.context.scene.cursor.location = (7, 7, 7)
    select([flat])
    run(bpy.ops.angelo.line_up, target="CURSOR", anchor="ORIGIN")
    check("line_up_origin_to_cursor", (flat.matrix_world.translation - Vector((7, 7, 7))).length < TOL)

    fresh()
    sizes = (0.2, 0.7, 0.4, 1.0, 0.3)
    row = [add("cube", "Row %d" % i, (i * 1.3 + (0.4 if i % 2 else 0), 0, 0), scale=(s, s, s))
           for i, s in enumerate(sizes)]
    select(row)
    run(bpy.ops.angelo.distribute, axis="X", anchor="GAPS")
    boxes = sorted(((min(p.x for p in world(o)[0]), max(p.x for p in world(o)[0])) for o in row))
    gaps = [b[0] - a[1] for a, b in zip(boxes, boxes[1:])]
    check("distribute_equal_gaps", max(gaps) - min(gaps) < 1e-4, str([round(g, 5) for g in gaps]))
    check("distribute_keeps_ends", abs(boxes[0][0] - (0 - 0.2)) < TOL)


def nearest_error(a, b):
    tree_ = KDTree(len(b))
    for i, p in enumerate(b):
        tree_.insert(p, i)
    tree_.balance()
    return max(tree_.find(p)[2] for p in a)


def mirror_across():
    fresh()
    pivot = add("cube", "Pivot", (2, 1, 0), (0, 0, 0.6), scale=(0.2, 0.2, 0.2))
    part = add("monkey", "Part", (3.5, 2, 0.5), (0.2, 0.1, 0.4))
    original = world(part)[0]
    select([part, pivot], pivot)
    run(bpy.ops.angelo.mirror_across, axis="X")
    frame = pivot.matrix_world
    reflect = frame @ Matrix.Diagonal((-1, 1, 1, 1)) @ frame.inverted()
    reflected = [reflect @ point for point in original]
    evaluated = world(part)[0]
    expected = original + reflected
    check("live_mirror_is_object_and_reflection", len(evaluated) <= len(expected) and
          max(nearest_error(expected, evaluated), nearest_error(evaluated, expected)) < TOL)
    part.modifiers.clear()
    run(bpy.ops.angelo.mirror_across, axis="X", method="COPY")
    copy = bpy.data.objects["Part Mirrored"]
    check("copy_is_reflection", nearest_error(reflected, world(copy)[0]) < TOL and
          copy.matrix_world.determinant() > 0 and signed_volume(copy) > 0)
    select([part])
    run(bpy.ops.angelo.mirror_across, axis="Z", method="COPY")   # AUTO with one object: the world origin.
    flipped = [Vector((p.x, p.y, -p.z)) for p in original]
    check("copy_across_world", nearest_error(flipped, world(bpy.data.objects["Part Mirrored.001"])[0]) < TOL)


def signed_volume(obj):
    points, tris = world(obj)
    return sum(points[a].dot(points[b].cross(points[c])) for a, b, c in tris) / 6


def messy_cube():
    """A cube whose faces were split apart (24 points), one face repeated on points of its own, two loose points, two
    faces flipped and a straight-line point added to one side."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2)
    bmesh.ops.split_edges(bm, edges=bm.edges[:])
    bm.faces.ensure_lookup_table()
    bm.faces.new([bm.verts.new(v.co) for v in bm.faces[0].verts][::-1])   # A repeated face on its own points.
    bm.verts.new((5, 5, 5))
    bm.verts.new((6, 5, 5))
    bm.faces.ensure_lookup_table()
    bmesh.ops.reverse_faces(bm, faces=[bm.faces[1], bm.faces[2]])
    bm.edges.ensure_lookup_table()
    edge = next(e for e in bm.edges if e.link_faces)
    bmesh.ops.subdivide_edges(bm, edges=[edge], cuts=1)
    mesh = bpy.data.meshes.new("Messy")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Messy", mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def tidy():
    fresh()
    obj = messy_cube()
    select([obj])
    result, seconds = run(bpy.ops.angelo.tidy_mesh, loose=True)
    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    open_edges = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    bm.free()
    check("tidy_cube", result == {"FINISHED"} and len(mesh.vertices) == 8 and len(mesh.polygons) == 6
          and open_edges == 0, "%d points, %d faces, %d open edges" % (len(mesh.vertices), len(mesh.polygons),
                                                                       open_edges))
    check("tidy_faces_outward", signed_volume(obj) > 0, "%.3f" % signed_volume(obj))

    fresh()
    monkey = add("monkey", "Split Monkey", calc_uvs=False)
    bm = bmesh.new()   # Blender's monkey itself has two pairs of coincident points: what merging alone leaves.
    bm.from_mesh(monkey.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=helpers_spec.MERGE_DISTANCE)
    original = (len(bm.verts), len(bm.faces))
    bm.free()
    bm = bmesh.new()
    bm.from_mesh(monkey.data)
    bmesh.ops.split_edges(bm, edges=bm.edges[:])
    bm.to_mesh(monkey.data)
    bm.free()
    select([monkey])
    run(bpy.ops.angelo.tidy_mesh, straight=False, normals=False)
    check("tidy_monkey_rejoins", (len(monkey.data.vertices), len(monkey.data.polygons)) == original,
          "%s -> %s" % (original, (len(monkey.data.vertices), len(monkey.data.polygons))))

    fresh()
    grid = add("grid", "Wire", x_subdivisions=4, y_subdivisions=4)
    bm = bmesh.new()
    bm.from_mesh(grid.data)
    bmesh.ops.delete(bm, geom=bm.faces[:], context="FACES_ONLY")
    bm.to_mesh(grid.data)
    bm.free()
    edges = len(grid.data.edges)
    select([grid])
    run(bpy.ops.angelo.tidy_mesh)
    check("tidy_keeps_a_wire_mesh", len(grid.data.edges) == edges)

    fresh()   # Latency at size with an authored corner layer and split face boundaries.
    dense = add("uv_sphere", "Dense", segments=512, ring_count=256, calc_uvs=True)
    bm = bmesh.new()
    bm.from_mesh(dense.data)
    bmesh.ops.split_edges(bm, edges=bm.edges[:])
    bm.to_mesh(dense.data)
    bm.free()

    def uvs():
        layer = dense.data.uv_layers.active.uv
        values = array('f', [0]) * (2 * len(layer))
        layer.foreach_get("vector", values)
        return sorted(zip(values[::2], values[1::2]))

    before = uvs()
    select([dense])
    result, seconds = run(bpy.ops.angelo.tidy_mesh)
    REPORT["timings"]["tidy_131k_authored_uv_faces_split_s"] = seconds
    check("dense_weld_keeps_authored_uvs", result == {"FINISHED"} and len(dense.data.vertices) < len(before)
          and uvs() == before)


def set_down_cost():
    """Time the full reviewed-script operator across overlapping support counts and evaluated mesh sizes."""
    cells = []
    for supports in (1, 6, 18):
        for side in (8, 20, 36):
            fresh()
            platforms = [add("grid", "Platform %d" % i, (0, 0, 1 - i / supports), (0.03, 0.05, i * 0.1),
                             size=2.5, x_subdivisions=side, y_subdivisions=side) for i in range(supports)]
            mover = add("uv_sphere", "Test load", (0, 0, 4), radius=0.5, segments=side, ring_count=side // 2)
            select([mover])
            support_triangles = sum(len(world(obj)[1]) for obj in platforms)
            mover_triangles = len(world(mover)[1])
            trials, finished = [], True
            for trial in range(4):
                mover.location.z = 4
                bpy.context.view_layer.update()
                result, seconds = run(bpy.ops.angelo.set_down)
                finished = finished and result == {"FINISHED"} and low_z(mover) > 0
                if trial:
                    trials.append(seconds)
                else:
                    warmup = seconds
            cells.append({"supports": supports, "mover_triangles": mover_triangles,
                          "support_triangles": support_triangles, "pair_upper_bound": mover_triangles * support_triangles,
                          "warmup_s": warmup, "trial_s": trials})
            check("set_down_cost_%d_supports_%d_sides" % (supports, side), finished)
    REPORT["timings"]["set_down_surface_grid"] = cells


def contracts():
    problems = helper_wheel_spec.check()
    for wheel in helper_wheel_spec.WHEELS.values():
        for choice in wheel.choices:
            if choice.operator is None:
                continue
            module, name = choice.operator.split(".")
            try:
                rna = getattr(getattr(bpy.ops, module), name).get_rna_type()
            except (AttributeError, KeyError):
                problems.append("%s: no operator %s" % (choice.id, choice.operator))
                continue
            problems.extend("%s: %s has no %s" % (choice.id, choice.operator, key) for key, _ in choice.properties
                            if key not in rna.properties)
    check("wheel_choices_are_real", not problems, "; ".join(problems))
    mismatches = []
    for declaration in helpers_ops.WRAPPED_OPS:
        module, name = declaration["operator"].split(".")
        rna = getattr(getattr(bpy.ops, module), name).get_rna_type()
        for parameter, prop in declaration["map"].items():
            spec_ = declaration["parameters"]["properties"][parameter]
            if prop not in rna.properties:
                mismatches.append("%s.%s missing" % (declaration["kind"], prop))
                continue
            default = rna.properties[prop].default if parameter not in helpers_ops.JSON_PARAMETERS else None
            close = isinstance(default, float) and abs(default - spec_.get("default", 0)) < 1e-9
            if default is not None and spec_.get("default") is not None and not (default == spec_["default"] or close):
                mismatches.append("%s.%s %r != %r" % (declaration["kind"], prop, default, spec_["default"]))
            if "enum" in spec_:
                items = {item.identifier for item in rna.properties[prop].enum_items}
                if set(spec_["enum"]) != items:
                    mismatches.append("%s.%s enum %s != %s" % (declaration["kind"], prop, sorted(spec_["enum"]),
                                                                sorted(items)))
    check("declarations_match_operators", not mismatches, "; ".join(mismatches))
    registered = wrapped_ops.registry()
    check("declarations_register", all(d["kind"] in registered for d in helpers_ops.WRAPPED_OPS))


def main():
    try:
        ensure_enabled()
        for phase in (contracts, set_down, place_origin, line_up_and_distribute, mirror_across, tidy, set_down_cost):
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_HELPERS", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
