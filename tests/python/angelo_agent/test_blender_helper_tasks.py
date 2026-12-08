# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's ``helpers`` set is gradable (eval_helper_tasks): each task's fixture fails its checks, and a
reference fix made with Quick Helpers passes them. Background; no GPU, account or network. Writes helper-tasks.json
under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

import eval_helper_tasks as tasks  # noqa: E402
import survey_checks  # noqa: E402
import survey_fixtures  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-helper-tasks"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}


def grade(task):
    scene = bpy.context.scene
    results = [survey_checks.KINDS[check["kind"]](bpy, scene, None, check) for check in task["result_checks"]]
    return all(passed for passed, _details in results), [details for _passed, details in results]


def names(objects):
    return json.dumps(list(objects))


def fix(task_id):
    """A reference fix through Quick Helpers' own operators (the agent's route in the B arm)."""
    ops = bpy.ops.angelo
    if task_id == "helpers_props":
        ops.set_down(objects=names(("Chair A", "Chair B", "Lamp", "Mug", "Book")))
    elif task_id == "helpers_row":
        ops.distribute(objects=names("Crate %d" % i for i in range(1, 6)), axis="X", anchor="GAPS")
    elif task_id == "helpers_tidy":
        ops.tidy_mesh(objects=names(("Statue",)), loose=True)
    elif task_id == "helpers_mirror":
        ops.mirror_across(objects=names(("Wing.L", "Fuselage")), active="Fuselage", axis="X", centre="ACTIVE")


def support_cutout(task, table, props):
    original = table.data
    original.calc_loop_triangles()
    points = [v.co.copy() for v in original.vertices]
    faces = [tuple(tri.vertices) for tri in original.loop_triangles]
    top = max(p.z for p in points)
    reference = tasks._world(bpy, table)
    top_faces = [face for face in faces if all(abs(points[i].z - top) < 1e-6 for i in face)]
    assert len(top_faces) == 2 and len(props) == 2
    for index, outer in enumerate(top_faces):
        # Keep the old vertices, edge midpoints and centroid. The new hole lies
        # strictly inside the triangle, near its corner farthest from either prop.
        far = max(range(3), key=lambda i: min(
            ((table.matrix_world @ points[outer[i]]) - obj.matrix_world.translation).length for obj in props))
        outer = outer[far:] + outer[:far]
        a, b, c = (points[i] for i in outer)
        center = 0.75 * a + 0.125 * (b + c)
        inside = [center.lerp(vertex, 0.2) for vertex in (a, b, c)]
        ids = tuple(range(len(points), len(points) + 3))
        ring = [face for face in faces if set(face) != set(outer)]
        for i, (out, inset) in enumerate(zip(outer, ids)):
            j = (i + 1) % 3
            ring.extend(((out, outer[j], ids[j]), (out, ids[j], inset)))
        shift = ((a + b + c) / 3 - center) / 2
        patch = [point + shift for point in inside]
        patch_ids = tuple(i + len(inside) for i in ids)
        for variant in ("filled", "cutout", "equal_area_cut_and_add"):
            mesh = bpy.data.meshes.new("Subdivided support")
            extra_points = patch if variant == "equal_area_cut_and_add" else []
            additional_faces = {"filled": [ids], "cutout": [], "equal_area_cut_and_add": [patch_ids]}
            mesh.from_pydata(points + inside + extra_points, [], ring + additional_faces[variant])
            table.data = mesh
            bpy.context.view_layer.update()
            actual = tasks._world(bpy, table)
            assert tasks._surface_error(reference, actual) <= tasks.SHAPE_TOL
            assert all(tasks.rest_contact(tasks._world(bpy, obj), actual)[0] for obj in props)
            if variant == "equal_area_cut_and_add":
                def area(geometry):
                    vertices, triangles = geometry
                    return sum((vertices[j] - vertices[i]).cross(vertices[k] - vertices[i]).length / 2
                               for i, j, k in triangles)

                assert abs(area(actual) - area(reference)) < area(reference) * 32 * 2 ** -23
            passed, details = grade(task)
            label = "support_" + variant + "_" + str(index)
            REPORT["checks"][label] = passed if variant == "filled" else not passed and all(
                "support surface coverage changed" in details[0][obj.name] for obj in props)
            REPORT["details"][label] = details
            table.data = original
            bpy.data.meshes.remove(mesh)
    bpy.context.view_layer.update()


def negative_control(task):
    scene, task_id = bpy.context.scene, task["id"]
    if task_id == "helpers_props":
        resting = (scene.objects[name] for name in ("Table", "Mug", "Book"))
        raised = [(obj, obj.location.z) for obj in resting]
        for obj, height in raised:
            obj.location.z = height + 4
        bpy.context.view_layer.update()
        passed, details = grade(task)
        support = scene.objects["Table"]
        still_touching = all(tasks.rest_contact(tasks._world(bpy, obj), tasks._world(bpy, support))[0]
                             for obj, _height in raised if obj != support)
        REPORT["checks"]["a_moved_table_with_the_props_still_in_contact_fails_placement_grading"] = (
            not passed and still_touching)
        REPORT["details"]["moved_table"] = details
        for obj, height in raised:
            obj.location.z = height
        bpy.context.view_layer.update()
        support_cutout(task, support, [obj for obj, _height in raised if obj != support])
        chair = scene.objects["Chair A"]
        mesh = bpy.data.meshes.new("Floor prop replacement")
        mesh.from_pydata([(0, 0, -chair.location.z), (1, 0, -chair.location.z), (0, 1, -chair.location.z)],
                         [], [(0, 1, 2)])
        chair.data = mesh
        bpy.context.view_layer.update()
        passed, details = grade(task)
        REPORT["checks"]["a_flattened_prop_at_the_correct_floor_height_fails_placement_grading"] = (
            not passed and abs(min(point.z for point in tasks._world(bpy, chair)[0])) < 1e-5)
        REPORT["details"]["replaced_prop"] = details
    elif task_id == "helpers_mirror":
        wing, centre = scene.objects["Wing.L"], scene.objects["Fuselage"]
        wing.modifiers.clear()
        to_plane = centre.matrix_world.inverted() @ wing.matrix_world
        from_plane = to_plane.inverted()
        for vertex in wing.data.vertices:
            point = to_plane @ vertex.co
            point.x = 0
            vertex.co = from_plane @ point
        wing.data.update()
        bpy.context.view_layer.update()
        passed, details = grade(task)
        REPORT["checks"]["flattened_wing_does_not_grade_as_a_mirror"] = (
            not passed and max(abs((to_plane @ vertex.co).x) for vertex in wing.data.vertices) < 1e-5)
        REPORT["details"]["flattened_wing"] = details
    elif task_id == "helpers_tidy":
        obj = scene.objects["Statue"]
        points, _tris = tasks._world(bpy, obj)
        low = [min(p[i] for p in points) for i in range(3)]
        high = [max(p[i] for p in points) for i in range(3)]
        middle = [(a + b) / 2 for a, b in zip(low, high)]
        extremes = []
        for axis in range(3):
            for value in (low[axis], high[axis]):
                point = middle.copy()
                point[axis] = value
                extremes.append(obj.matrix_world.inverted() @ Vector(point))
        # A closed, outward octahedron with the exact same world-space extrema.
        mesh = bpy.data.meshes.new("Same bounds replacement")
        faces = [(x, y, z) if (x + y + z) % 2 else (x, z, y)
                 for x in (0, 1) for y in (2, 3) for z in (4, 5)]
        mesh.from_pydata(extremes, [], faces)
        obj.data = mesh
        bpy.context.view_layer.update()
        passed, details = grade(task)
        measured = details[0]
        replacement, _tris = tasks._world(bpy, obj)
        same_bounds = all(abs(min(p[i] for p in replacement) - low[i]) < 1e-5 and
                          abs(max(p[i] for p in replacement) - high[i]) < 1e-5 for i in range(3))
        REPORT["checks"]["same_bounds_with_a_different_surface_fails_tidy_grading"] = (
            same_bounds and not passed and not measured["shape_kept"] and measured["signed_volume"] > 0
            and not any(measured[key] for key in ("open_edges", "loose_points", "doubled_points")))
        REPORT["details"]["same_bounds_replacement"] = details


def main():
    try:
        import addon_utils
        for task in tasks.build_helper_tasks():
            REPORT["phase"] = task["id"]
            bpy.ops.wm.read_factory_settings(use_empty=True)
            if not hasattr(bpy.types, "ANGELO_OT_set_down"):
                addon_utils.enable("angelo_agent", default_set=True)
            for fixture in task["fixtures"]:
                survey_fixtures.apply(bpy, bpy.context.scene, fixture)
            before, before_details = grade(task)
            REPORT["checks"][task["id"] + ":fixture_fails"] = not before
            REPORT["details"][task["id"] + ":before"] = before_details
            fix(task["id"])
            after, after_details = grade(task)
            REPORT["checks"][task["id"] + ":reference_fix_passes"] = after
            REPORT["details"][task["id"] + ":after"] = after_details
            negative_control(task)
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helper-tasks.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_HELPER_TASKS", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
