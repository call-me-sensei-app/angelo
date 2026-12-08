# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact identity, live source dependencies and occupied Follow Surface footprints."""

from math import cos, sin, tau
from unittest.mock import patch

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from angelo_agent import detail_insert
from angelo_agent.detail_insert_validation import _encloses, _shell_triangles, preserves_boundaries, topology
from test_blender_detail_insert import _assert_cancelled, box_detail, check, fresh, from_bm, run


def _block(name, a, b, offset=(0, 0, 0)):
    bm = bmesh.new()
    centre = [(low + high) * 0.5 - shift for low, high, shift in zip(a, b, offset)]
    size = [high - low for low, high in zip(a, b)]
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(centre) @ Matrix.Diagonal((*size, 1.0)))
    return from_bm(name, bm, Matrix.Translation(offset))


def _raw_exact(first, second, samples, label):
    """Actual modifier result, exercising both vertex allocation branches of the Exact solver."""
    name = "Original point payload"
    for obj, base in ((first, 100), (second, 1000)):
        layer = obj.data.attributes.new(name, 'INT', 'POINT')
        layer.data.foreach_set("value", [base + i for i in range(len(obj.data.vertices))])
    bpy.context.view_layer.update()
    world_to_first = first.matrix_world.inverted()
    expected = {}
    for obj, point in zip((first, second), samples, strict=True):
        coordinates = {tuple(world_to_first @ obj.matrix_world @ v.co): v.index for v in obj.data.vertices}
        local = tuple(world_to_first @ Vector(point))
        expected[local] = obj.data.attributes[name].data[coordinates[local]].value
    # The operator evaluates its operands in a private Main and scene (detail_insert_stage.union); so does this.
    with bpy.data.temp_data() as data, bpy.context.temp_override(blend_data=data):
        scene = data.scenes.new("Exact point provenance")
        staged = []
        for obj in (first, second):
            copy = data.objects.new(obj.name, obj.data.copy())
            copy.matrix_world = obj.matrix_world
            scene.collection.objects.link(copy)
            staged.append(copy)
        modifier = staged[0].modifiers.new("Exact point provenance", 'BOOLEAN')
        modifier.solver, modifier.operation, modifier.object, modifier.use_self = 'EXACT', 'UNION', staged[1], True
        result = detail_insert._evaluate_union(staged[0], scene)
        layer = result.attributes.get(name) if result is not None else None
        observed = {tuple(v.co): layer.data[v.index].value for v in result.vertices
                    if tuple(v.co) in expected} if layer is not None else {}
        common = world_to_first @ Vector((-1, -1, -1))
        merged = sum(v.co == common for v in result.vertices) if result is not None else 0
    check(f"exact_point_attributes_use_operand_offsets_{label}", observed == expected and merged == 1,
          expected=list(expected.items()), observed=list(observed.items()), expected_common_vertices=1,
          common_vertices=merged)


def exact_operands():
    for reverse in (False, True):
        for translated in (False, True):
            fresh()
            a = _block("Wide base", (-1, -1, -1), (1, 1, 0))
            b = _block("Raised corner", (-1, -1, -1), (-0.25, -0.5, 0.375),
                       (0.25, 0.5, 0.125) if translated else (0, 0, 0))
            samples = [(1, 1, -1), (-0.25, -0.5, 0.375)]
            target, source = (b, a) if reverse else (a, b)
            label = f"{'reversed' if reverse else 'forward'}_{'translated' if translated else 'identity'}"
            _raw_exact(target, source, samples[::-1] if reverse else samples, label)
            bpy.context.view_layer.update()
            if translated:
                bm = bmesh.new()
                bm.from_mesh(target.data)
                corner = next(v for v in bm.verts if target.matrix_world @ v.co == Vector((-1, -1, -1)))
                bm.edges.new((corner, bm.verts.new(corner.co + Vector((-0.125, -0.125, -0.25)))))
                bm.to_mesh(target.data)
                bm.free()
            else:
                corner = next(v for v in target.data.vertices if target.matrix_world @ v.co == Vector((-1, -1, -1)))
                target.modifiers.new("One bound point", 'HOOK').vertex_indices_set([corner.index])
            _assert_cancelled(f"insert_refuses_ambiguous_exact_point_{label}", target, source,
                              detail_insert.LOST_BINDING, conform=False)

    fresh()
    target = _block("Plate with coincident point", (-1, -1, -0.75), (1, 1, 0))
    source = box_detail("Unrelated insert", Matrix.Identity(4))
    bm = bmesh.new()
    bm.from_mesh(target.data)
    position = min((v.co.copy() for v in bm.verts), key=lambda co: tuple(co))
    bm.verts.new(position)
    bm.to_mesh(target.data)
    bm.free()
    corners = [v for v in target.data.vertices if v.co == position]
    anchor = next(v for v in corners if any(v.index in edge.vertices for edge in target.data.edges))
    target.modifiers.new("Point on the shell", 'HOOK').vertex_indices_set([anchor.index])
    _assert_cancelled("insert_refuses_a_second_target_vertex_at_the_bound_position", target, source,
                      detail_insert.LOST_BINDING, conform=False)


def source_users():
    for kind in ("constraint", "modifier", "driver", "nested_instance"):
        fresh()
        scene = bpy.context.scene
        target = _block("Surface", (-1, -1, -0.5), (1, 1, 0))
        source = box_detail("Source", Matrix.Identity(4))
        collections = []
        if kind == "constraint":
            source.location.z = 0.02
            target.location.z = -0.02
            constraint = target.constraints.new('COPY_LOCATION')
            constraint.target, constraint.use_offset = source, True
            retained = lambda: constraint.target == source
        elif kind == "modifier":
            observer = _block("Modifier user", (4, 0, 0), (5, 1, 1))
            modifier = observer.modifiers.new("Live offset", 'ARRAY')
            modifier.use_object_offset, modifier.offset_object = True, source
            retained = lambda: modifier.offset_object == source
        elif kind == "driver":
            observer = bpy.data.objects.new("Driver user", None)
            scene.collection.objects.link(observer)
            driver = observer.driver_add("location", 0).driver
            driver.type = 'AVERAGE'
            variable = driver.variables.new()
            variable.type = 'SINGLE_PROP'
            variable.targets[0].id = source
            variable.targets[0].data_path = "location.z"
            retained = lambda: variable.targets[0].id == source
        else:
            outer = bpy.data.collections.new("Instance root")
            inner = bpy.data.collections.new("Source's collection")
            collections = [inner, outer]
            scene.collection.children.link(outer)
            outer.children.link(inner)
            inner.objects.link(source)
            scene.collection.objects.unlink(source)
            observer = bpy.data.objects.new("Root instance", None)
            scene.collection.objects.link(observer)
            observer.location.x = 5
            observer.instance_type, observer.instance_collection = 'COLLECTION', outer
            retained = lambda: observer.instance_collection == outer and inner.objects.get(source.name) == source
        try:
            _assert_cancelled(f"require_keep_detail_for_{kind}", target, source, detail_insert.KEEP_REQUIRED)
            status, facts = run(target, source, keep_detail=True)
            protected = retained() if status == {'FINISHED'} else False
            check(f"keep_detail_preserves_{kind}", status == {'FINISHED'} and protected,
                  expected="successful union with the same source reference", status=sorted(status),
                  reference_retained=protected, facts=facts)
        finally:
            for collection in collections:
                bpy.data.collections.remove(collection)


def _landings(matrix):
    """The vertical riser is inside the footprint. The one up-facing route around it lies beyond Y=1."""
    bm = bmesh.new()
    v = [bm.verts.new(co) for co in ((-1, -1, 0), (0, -1, 0), (0, 1, 0), (-1, 1, 0),
                                   (0, -1, 0.4), (1, -1, 0.4), (1, 1, 0.4), (0, 1, 0.4),
                                   (1, 2, 0.4), (-1, 2, 0), (0, 1.65, 0.2))]
    for face in ((0, 1, 2, 3), (4, 5, 6, 7), (2, 1, 4, 7),
                 (3, 2, 10), (2, 7, 10), (7, 6, 10), (6, 8, 10), (8, 9, 10), (9, 3, 10)):
        bm.faces.new([v[i] for i in face])
    bm.normal_update()
    return from_bm("Two landings and a ramp", bm, matrix)


def _annulus(name, sides, inner, outer, bottom, top, matrix):
    bm = bmesh.new()
    a, b, c, d = [[bm.verts.new((radius * cos(tau * i / sides), radius * sin(tau * i / sides), z))
                   for i in range(sides)] for radius, z in ((inner, bottom), (outer, bottom),
                                                            (outer, top), (inner, top))]
    for i in range(sides):
        j = (i + 1) % sides
        for face in ((a[i], a[j], b[j], b[i]), (b[i], b[j], c[j], c[i]),
                     (c[i], c[j], d[j], d[i]), (d[i], d[j], a[j], a[i])):
            bm.faces.new(face)
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return from_bm(name, bm, matrix)


def occupied_footprints():
    matrices = (Matrix.Identity(4), Matrix.Translation((2.2, -1.6, 0.75)) @ Matrix.Rotation(0.47, 4, 'X'))
    for i, matrix in enumerate(matrices):
        fresh()
        target = _landings(matrix)
        source = box_detail("Spanning the step", matrix @ Matrix.Translation((0, 0, 0.02)))
        with patch.object(detail_insert, "_evaluate_union", wraps=detail_insert._evaluate_union) as evaluate:
            _assert_cancelled(f"outside_ramp_does_not_join_the_footprint_{i}", target, source,
                              detail_insert.OFF_SURFACE)
        check(f"outside_ramp_refused_before_exact_{i}", evaluate.call_count == 0,
              expected_boolean_calls=0, observed_boolean_calls=evaluate.call_count,
              landings_z=[0, 0.4], ramp_min_y=1, footprint_max_y=0.125)

        fresh()
        target = _annulus("Through-hole plate", 16 + i * 3, 0.6, 1.55, -0.35, 0, matrix)
        source = _annulus("Annular detail", 20 + i * 5, 0.84, 1.13, 0, 0.1,
                          matrix @ Matrix.Translation((0, 0, 0.02)))
        status, facts = run(target, source)
        result = bmesh.new()
        try:
            result.from_mesh(target.data)
            tree = BVHTree.FromBMesh(result)
            centre = tree.ray_cast(Vector((0, 0, 2)), Vector((0, 0, -1)), 3)[0]
        finally:
            result.free()
        check(f"annulus_joins_and_keeps_the_centre_open_{i}",
              status == {'FINISHED'} and centre is None and facts.get("non_manifold_after") == 0,
              expected="joined closed solid with a clear central ray", status=sorted(status),
              centre_hit=None if centre is None else tuple(centre), facts=facts)


def rounded_oblique_perimeters():
    cases = (((2**26, 0, 0), (2**26 + 32, 3, 0), (0, 0, 2), 2),
             ((0, -(2**27), 0), (0, -(2**27) + 64, 5), (2, 0, 0), 0))
    for i, (a, b, rise, bend_axis) in enumerate(cases):
        bm = bmesh.new()
        clone = None
        try:
            corners = Vector(a), Vector(b), Vector(b) + Vector(rise), Vector(a) + Vector(rise)
            bm.faces.new([bm.verts.new(co) for co in corners])
            bm.normal_update()
            clone = bm.copy()
            edge = next(e for e in clone.edges if {tuple(v.co) for v in e.verts} == {a, b})
            _, midpoint = bmesh.utils.edge_split(edge, edge.verts[0], 0.375)
            # Write the rounded coordinates of a point exactly on the source line in double.
            midpoint.co = tuple(x + 0.375 * (y - x) for x, y in zip(a, b))
            clone.normal_update()
            original = topology(bm)
            rounded = tuple(midpoint.co)
            accepted = preserves_boundaries(original, topology(clone, [1]), [1])
            midpoint.co[bend_axis] += 0.0625
            clone.normal_update()
            refused = not preserves_boundaries(original, topology(clone, [1]), [1])
            check(f"oblique_perimeter_float32_coverage_{i}", accepted and refused,
                  expected="accept rounding and refuse a representable perpendicular bend",
                  accepted=accepted, refused=refused, rounded=rounded, bent=tuple(midpoint.co))
        finally:
            if clone is not None:
                clone.free()
            bm.free()


def cavity_winding():
    import numpy as np

    fresh()
    box = _block("A shell at the old ray graze", (1, 1, 2.5), (2, 2, 3.5))
    bm = bmesh.new()
    try:
        bm.from_mesh(box.data)
        triangles, _low, _high = _shell_triangles(topology(bm).shells[0])
        grazed = _encloses(triangles, np.array((0, 0, 0)))
        enclosed = _encloses(triangles, np.array((1.5, 1.5, 3.0)))
        check("grazing_ray_cannot_assign_a_cavity_to_the_wrong_shell", not grazed and enclosed,
              expected=[False, True], observed=[bool(grazed), bool(enclosed)], graze=(1, 2, 3))
    finally:
        bm.free()

    bm = bmesh.new()
    try:
        v = [bm.verts.new(co) for co in ((0, 0, 0), (2, 0, 0), (0, 2, 0), (0, 0, 2))]
        for face in ((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)):
            bm.faces.new([v[i] for i in face])
        bm.normal_update()
        triangles, low, high = _shell_triangles(topology(bm).shells[0])
        outside = np.array((1.3, 1.2, 0.6))
        inside = np.array((0.2, 0.4, 0.5))
        is_outside = not _encloses(triangles, outside)
        enclosed = _encloses(triangles, inside)
        check("cavity_winding_distinguishes_tetrahedron_from_its_bounds",
              bool(((low < outside) & (outside < high)).all()) and is_outside and enclosed,
              expected="box-contained point outside shell and inside point enclosed",
              box_contained=bool(((low < outside) & (outside < high)).all()), outside=is_outside, inside=bool(enclosed))
    finally:
        bm.free()
