# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail's material, binding, transaction, placement and topology regressions."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from unittest.mock import patch

import bmesh
import bpy
from mathutils import Matrix, Vector

from test_blender_detail_insert import (_assert_cancelled, box_detail, check, cylinder, finish, fresh,  # noqa: E402
                                        from_bm, report, run, slab)
from detail_insert_curved_cases import curved_targets  # noqa: E402
from angelo_agent import detail_insert
from angelo_agent.detail_insert_mesh import FLOAT_EPSILON, LooseGeometry
from angelo_agent.detail_insert_validation import preserves_boundaries, topology
from detail_insert_round4_cases import cavity_winding, exact_operands, occupied_footprints, rounded_oblique_perimeters, source_users
from detail_insert_round6_cases import (authored_data, changes_during_exact, guide_and_timings, operand_admission,
                                        protected_fans_and_containment, reflected_and_open_parts, retained_sources,
                                        topology_and_sheet)
from detail_insert_preservation_cases import cut_sheet, inner_shells
from detail_insert_visibility_cases import CASES as visibility_cases
from detail_insert_curved_shapes_cases import CASES as shaped_cases


def plate():
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((2.0, 2.0, 1.0, 1.0)))
    return from_bm("Plate", bm)


def materials():
    for variant in ("two_slots", "object_override", "slotless"):
        fresh()
        target = plate()
        detail = box_detail("Detail", Matrix.Translation((0.12, -0.15, 0.5)))
        a, b, c, d, override = (bpy.data.materials.new(name) for name in "ABCDE")
        for material in (a, b):
            target.data.materials.append(material)
        for face in target.data.polygons:
            face.material_index = int(face.normal.z < 0.9)
        if variant != "slotless":
            for material in (c, d):
                detail.data.materials.append(material)
            for face in detail.data.polygons:
                face.material_index = int(face.normal.z > 0.9)
        if variant == "object_override":
            detail.material_slots[1].link = 'OBJECT'
            detail.material_slots[1].material = override
        collision = target.data.attributes.new("_angelo_detail_slot", 'INT', 'FACE')
        collision.data.foreach_set("value", [23] * len(target.data.polygons))
        status, facts = run(target, detail)
        slots = [slot.material for slot in target.material_slots]
        top, sides, surface = set(), set(), set()
        for face in target.data.polygons:
            material = slots[face.material_index]
            group = surface if face.center.z <= 0.50001 else top if face.normal.z > 0.9 else sides
            group.add(material)
        expected_top = None if variant == "slotless" else override if variant == "object_override" else d
        expected_side = None if variant == "slotless" else c
        check(f"{variant}_materials_follow_their_own_faces",
              status == {'FINISHED'} and top == {expected_top} and sides == {expected_side} and surface == {a, b},
              facts=facts)
        check(f"{variant}_artist_slot_attribute_survives",
              "_angelo_detail_slot.1" not in target.data.attributes and
              any(value.value == 23 for value in target.data.attributes["_angelo_detail_slot"].data))

    for slot in (0, 1):
        fresh()
        target = plate()
        a, b, paint = (bpy.data.materials.new(name) for name in ("Existing A", "Existing B", "Detail paint"))
        for material in (a, b):
            target.data.materials.append(material)
        shared = bpy.data.objects.new("Shared material user", target.data)
        bpy.context.scene.collection.objects.link(shared)
        overridden = target if slot == 0 else shared
        overridden.material_slots[slot].link = 'OBJECT'
        overridden.material_slots[slot].material = paint if slot == 0 else b
        intended = paint if slot == 0 else a
        if slot == 1:
            shared.material_slots[0].link = 'OBJECT'
            shared.material_slots[0].material = paint
        source = box_detail("Shared target detail", Matrix.Translation((0, 0, 0.5)))
        source.data.materials.append(intended)
        status, facts = run(target, source)
        faces = [face for face in target.data.polygons if face.center.z > 0.50001]
        seen = {user.name: [getattr(user.material_slots[f.material_index].material, "name", None) for f in faces
                            if f.material_index < len(user.material_slots)]
                for user in (target, shared)}
        check(f"detail_slot_has_one_material_across_shared_users_{slot}", status == {'FINISHED'} and
              bool(faces) and all(set(values) == {intended.name} for values in seen.values()) and
              len(target.data.materials) == 3, expected=intended.name, expected_slots=3, status=sorted(status),
              observed=seen, slots=len(target.data.materials), facts=facts)


def with_wire(target, attached):
    bm = bmesh.new()
    bm.from_mesh(target.data)
    # Layers first: adding one reallocates the elements' data, which invalidates element references held before.
    tag = bm.edges.layers.float.new("Guide weight")
    vertex_tag = bm.verts.layers.int.new("Guide ID")
    wire_start = min(bm.verts, key=lambda v: sum(v.co)) if attached else bm.verts.new((-1.7, -1.2, 1.0))
    wire_end = bm.verts.new((-2.2, -1.6, 0.9))
    edge = bm.edges.new((wire_start, wire_end))
    edge.seam = True
    edge[tag] = 0.75
    point = bm.verts.new((3.0, 0.2, -0.1))
    point[vertex_tag] = 17
    guide = {tuple(wire_start.co), tuple(wire_end.co)}
    loose_point = tuple(point.co)
    bm.to_mesh(target.data)
    bm.free()
    return guide, loose_point


def _vertex_parent(mesh_user, indices):
    child = bpy.data.objects.new("Vertex child", None)
    bpy.context.scene.collection.objects.link(child)
    child.parent = mesh_user
    child.parent_type = 'VERTEX' if len(indices) == 1 else 'VERTEX_3'
    child.parent_vertices = (*indices, 0, 0)[:3]
    return child


def loose_and_bound():
    for attached in (False, True):
        fresh()
        target = plate()
        guide, point = with_wire(target, attached)
        detail = box_detail("Detail", Matrix.Translation((0.15, 0.2, 0.5)))
        shared = bpy.data.objects.new("Other mesh user", target.data)
        bpy.context.scene.collection.objects.link(shared)
        shared.location.x = 4.0
        bpy.context.view_layer.update()
        mesh = target.data
        guide_indices = [v.index for v in mesh.vertices if tuple(v.co) in guide]
        # Bottom corners away from the detail, other than the guide's own start (an attached guide begins on one).
        far = [v.index for v in mesh.vertices if v.co.z == -0.5 and v.index not in guide_indices]
        hook = target.modifiers.new("Guide Hook", 'HOOK')
        hook.vertex_indices_set([*guide_indices, far[0]])
        shared_hook = shared.modifiers.new("Shared Hook", 'HOOK')
        shared_hook.vertex_indices_set([far[-1]])
        parent_count = 3 if attached else 1
        child = _vertex_parent(shared, far[:parent_count])

        def bindings():
            return (sorted(tuple(target.matrix_world @ mesh.vertices[i].co) for i in hook.vertex_indices),
                    tuple(shared.matrix_world @ mesh.vertices[shared_hook.vertex_indices[0]].co),
                    tuple(tuple(shared.matrix_world @ mesh.vertices[i].co)
                          for i in child.parent_vertices[:parent_count]))

        before = bindings()
        status, facts = run(target, detail)
        result_bm = bmesh.new()
        result_bm.from_mesh(mesh)
        try:
            wires = [e for e in result_bm.edges if e.is_wire]
            tagged = mesh.attributes.get("Guide ID")
            weights = result_bm.edges.layers.float.get("Guide weight")
            check(f"wire_and_isolated_point_survive_{attached}",
                  status == {'FINISHED'} and len(wires) == 1 and {tuple(v.co) for v in wires[0].verts} == guide and
                  sum(bool(v.link_faces) for v in wires[0].verts) == int(attached) and
                  wires[0].seam and weights is not None and wires[0][weights] == 0.75 and
                  tagged is not None and any(tuple(v.co) == point and tagged.data[v.index].value == 17
                                             for v in mesh.vertices), facts=facts)
        finally:
            result_bm.free()
        check(f"all_mesh_users_keep_their_bound_world_points_{attached}",
              status == {'FINISHED'} and target.data == shared.data == mesh and bindings() == before)


def lost_binding():
    for is_hook in (True, False):
        fresh()
        target = slab()
        z = max(v.co.z for v in target.data.vertices)
        swallowed = min((v for v in target.data.vertices if v.co.z == z), key=lambda v: v.co.xy.length)
        detail = box_detail("Detail", Matrix.Translation(swallowed.co))
        if is_hook:
            hook = target.modifiers.new("At the seam", 'HOOK')
            hook.vertex_indices_set([swallowed.index])
        else:
            _vertex_parent(target, [swallowed.index])
        _assert_cancelled(f"swallowed_binding_refuses_before_commit_{is_hook}", target, detail,
                          detail_insert.LOST_BINDING, keep_detail=True)

    for shape in (slab, cylinder):
        fresh()
        target = shape()
        bm = bmesh.new()
        bm.from_mesh(target.data)
        if shape is cylinder:
            bmesh.ops.poke(bm, faces=[face for face in bm.faces if face.normal.z > 0.9])
        z = max(vert.co.z for vert in bm.verts)
        anchor = min((v for v in bm.verts if v.co.z == z), key=lambda v: v.co.xy.length)
        location = anchor.co.copy()
        bm.edges.new((anchor, bm.verts.new(location + Vector((0.03, 0.02, 0.6)))))
        bm.to_mesh(target.data)
        bm.free()
        source = box_detail("On the wire anchor", Matrix.Translation(location))
        _assert_cancelled(f"swallowed_surface_anchor_refuses_{shape.__name__}", target, source,
                          detail_insert.LOST_BINDING, keep_detail=True)


def exact_point_identity():
    """Exercise the binding matcher with the values Exact writes, including its zero default."""
    from contextlib import ExitStack

    def triangles(points, ids=None):
        bm = bmesh.new()
        layer = bm.verts.layers.int.new("Exact point index") if ids is not None else None
        for i, co in enumerate(points):
            x, y, z = co
            first = bm.verts.new(co)
            bm.faces.new((first, bm.verts.new((x + i + 1, y + 1, z)), bm.verts.new((x, y + i + 1, z + 1))))
            if layer is not None:
                first[layer] = ids[i]
        return bm

    point = (0, 0, 0)
    near = (FLOAT_EPSILON / 4, 0, 0)
    original = triangles([point, point])
    try:
        loose = LooseGeometry(original)
        for name, points, ids, bound, expected in (
            ("nearby_detail", [near], [-1], {0}, None),
            ("nearby_same_id", [near], [1], {0}, None),
            ("new_intersection", [point], [0], {0}, None),
            ("coincident_distinct", [point, point], [1, 4], {0, 3}, {0: 0, 3: 3}),
            ("coincident_fused", [point], [1], {0, 3}, None),
            ("duplicate_source_identity", [point, point], [1, 1], {0}, None),
        ):
            with ExitStack() as temp:
                result = triangles(points, ids)
                temp.callback(result.free)
                actual = loose.append_and_map(result, bound, "Exact point index", temp)
                check("exact_binding_" + name, actual == expected, points=points, carried=ids,
                      bound=sorted(bound), expected=expected, observed=actual)
    finally:
        original.free()


def disposition():
    fresh()
    target = plate()
    detail = box_detail("Excluded detail", Matrix.Translation((0.0, 0.0, 0.5)))
    collection = bpy.data.collections.new("Excluded layer")
    scene = bpy.context.scene
    scene.collection.children.link(collection)
    collection.objects.link(detail)
    scene.collection.objects.unlink(detail)
    bpy.context.view_layer.layer_collection.children[collection.name].exclude = True
    try:
        _assert_cancelled("keep_detail_requires_a_view_layer_base", target, detail, detail_insert.EXCLUDED,
                          detail=detail.name, keep_detail=True)
    finally:
        bpy.data.collections.remove(collection)

    for keep in (False, True):
        fresh()
        target = plate()
        detail = box_detail("Detail", Matrix.Translation((0.0, 0.0, 0.5)))
        child = _vertex_parent(target, [0])
        shared = bpy.data.objects.new("Shared slotless mesh", target.data)
        bpy.context.scene.collection.objects.link(shared)
        if keep:
            target.data.materials.append(bpy.data.materials.new("Existing target paint"))
        faces = len(target.data.polygons)
        slots = len(target.data.materials)
        added_slots = 1 if slots else 2
        reached_write = []

        def fail(context, source, keeping):
            if source == detail and keeping == keep and child.parent == target and len(target.data.polygons) != faces:
                reached_write.append((len(target.data.materials), len(target.material_slots),
                                      len(shared.material_slots)))
            raise RuntimeError("Injected source disposition error")

        with patch.object(detail_insert, "_dispose_detail", side_effect=fail):
            _assert_cancelled(f"failed_disposition_restores_geometry_materials_and_bindings_{keep}", target, detail,
                              detail_insert.DISPOSITION_FAILED, paint_target=False, keep_detail=keep)
        restored = (len(target.data.materials), len(target.material_slots), len(shared.material_slots))
        check(f"slot_counts_restore_after_disposition_error_{keep}", restored == (slots,) * 3 and
              reached_write == [(slots + added_slots,) * 3], expected_baseline=(slots,) * 3,
              expected_written=(slots + added_slots,) * 3, written=reached_write, restored=restored)


def source_scope():
    for other_scene in (True, False):
        fresh()
        target = plate()
        source = box_detail("Required source", Matrix.Translation((0, 0, 0.5)))
        bpy.context.view_layer.update()
        scene = bpy.data.scenes.new("Shared detail scene") if other_scene else None
        if scene is not None:
            scene.collection.objects.link(source)
        else:
            target.parent = source
            target.matrix_parent_inverse = source.matrix_world.inverted()
        bpy.context.view_layer.update()
        try:
            expected = tuple(tuple(row) for row in target.matrix_world)
            _assert_cancelled(f"refuse_deleting_a_required_source_{other_scene}", target, source,
                              detail_insert.KEEP_REQUIRED)
            status, facts = run(target, source, keep_detail=True)
            bpy.context.view_layer.update()
            world = tuple(tuple(row) for row in target.matrix_world)
            retained = scene.objects.get(source.name) == source if scene is not None else target.parent == source
            check(f"keep_detail_preserves_dependency_{other_scene}", status == {'FINISHED'} and world == expected and
                  retained, expected_world=expected, observed_world=world, dependency_retained=retained,
                  status=sorted(status), facts=facts)
        finally:
            if scene is not None:
                bpy.data.scenes.remove(scene)


def extrude_section(outline):
    bm = bmesh.new()
    sections = [[bm.verts.new((x, y, z)) for y, z in outline] for x in (-1.5, 1.5)]
    start, end = sections
    bm.faces.new(list(reversed(start)))
    bm.faces.new(end)
    for i in range(len(outline)):
        j = (i + 1) % len(outline)
        bm.faces.new((start[i], start[j], end[j], end[i]))
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return from_bm("Section", bm)


def conformance():
    cases = (
        ("under_a_lip", [(-1.5, -0.6), (1.5, -0.6), (1.5, 0), (-0.6, 0),
                         (-0.6, 0.52), (0.7, 0.52), (0.7, 0.82), (-1.5, 0.82)], 0.0, 0.02, 0.0),
        ("above_the_step", [(-1.5, -0.7), (1.5, -0.7), (1.5, 0), (0, 0), (0, 0.35), (-1.5, 0.35)],
         -0.35, 0.26, 0.35),
    )
    for name, outline, y, base, height in cases:
        fresh()
        target = extrude_section(outline)
        detail = box_detail("Detail", Matrix.Translation((0.0, y, base)))
        paint = bpy.data.materials.new("Placed detail")
        detail.data.materials.append(paint)
        status, facts = run(target, detail)
        slots = [slot.material for slot in target.material_slots]
        raised = [face.center.z for face in target.data.polygons if slots and slots[face.material_index] == paint]
        check(f"nearest_up_facing_surface_{name}",
              status == {'FINISHED'} and raised and all(height < z < height + 0.13 for z in raised),
              expected_range=(height, height + 0.13), observed_heights=raised, status=sorted(status), facts=facts)
    for (name, outline, _y, base, _height), centre in zip(cases, (-0.55, 0.04), strict=True):
        fresh()
        target = extrude_section(outline)
        detail = box_detail("Straddling detail", Matrix.Translation((0.0, centre, base if name == "under_a_lip" else 0.02)))
        with patch.object(detail_insert, "_evaluate_union", wraps=detail_insert._evaluate_union) as evaluate:
            _assert_cancelled(f"follow_surface_refuses_two_sheets_{name}", target, detail, detail_insert.OFF_SURFACE)
        check(f"patch_refusal_precedes_exact_{name}", evaluate.call_count == 0,
              expected_boolean_calls=0, observed_boolean_calls=evaluate.call_count, centre_y=centre)
    fresh()
    target = extrude_section(cases[0][1])
    detail = box_detail("A tall detail touching the underside of the lip", Matrix.Translation((0, 0, 0.02)))
    detail.scale.z = 5.5  # Its base fits on the floor. The top creates a second seam under the lip.
    with patch.object(detail_insert, "seam_on_patch", wraps=detail_insert.seam_on_patch) as seam:
        _assert_cancelled("follow_surface_refuses_a_union_seam_on_the_lip", target, detail, detail_insert.OFF_SURFACE)
    check("lip_seam_is_checked_after_a_complete_conformance", seam.call_count == 1,
          expected_seam_checks=1, observed_seam_checks=seam.call_count)
    fresh()
    target = plate()
    detail = box_detail("Across the plate edge", Matrix.Translation((0.95, 0.0, 0.5)))
    _assert_cancelled("partial_follow_surface_miss_preserves_both_operands", target, detail, detail_insert.OFF_SURFACE)


def split_boundary():
    for offset in (0.0, 1e8):
        bm = bmesh.new()
        bm.faces.new([bm.verts.new((offset, y, z)) for y, z in ((0, 0), (2, 0), (2, 1), (0, 1))])
        bm.normal_update()
        clone = bm.copy()
        try:
            edge = next(iter(clone.edges))
            _, midpoint = bmesh.utils.edge_split(edge, edge.verts[0], 0.4)
            clone.normal_update()
            original, split = topology(bm), topology(clone, [1])
            same = preserves_boundaries(original, split, [1])
            check(f"split_preserves_the_open_perimeter_{offset}", same and split.non_manifold == 5,
                  expected=True, observed=same, count=split.non_manifold)
            midpoint.co.y += 0.1   # Across the split edge (it runs along z at y = 0, where 0.1 is representable).
            clone.normal_update()
            bent = preserves_boundaries(original, topology(clone, [1]), [1])
            check(f"bend_is_refused_at_the_same_perimeter_count_{offset}", not bent,
                  expected=False, observed=bent, point=tuple(midpoint.co))
        finally:
            clone.free()
            bm.free()

    fresh()
    target = plate()
    bm = bmesh.new()
    bm.from_mesh(target.data)
    bmesh.ops.delete(bm, geom=[face for face in bm.faces if face.normal.z < -0.9], context='FACES_ONLY')
    bm.to_mesh(target.data)
    bm.free()
    source = box_detail("Above an open underside", Matrix.Translation((0.21, -0.1, 0.5)))
    status, facts = run(target, source)
    check("open_target_union_keeps_the_original_perimeter", status == {'FINISHED'} and
          facts.get("boundaries_preserved") and facts.get("non_manifold_before") == facts.get("non_manifold_after") == 4,
          expected_boundary_edges=4, status=sorted(status), facts=facts)


def cavity():
    for on_tank in (False, True):
        fresh()
        target = cylinder() if on_tank else plate()
        part = bmesh.new()
        if on_tank:
            bmesh.ops.create_cone(part, segments=12, radius1=0.5, radius2=0.3, depth=0.8, cap_ends=True,
                                  matrix=Matrix.Translation((0.0, 0.0, 0.29)))
        else:
            bmesh.ops.create_cube(part, size=0.8, matrix=Matrix.Translation((0.1, 0.1, 0.29)))
        inside = bmesh.ops.create_cube(part, size=0.2, matrix=Matrix.Translation((0.1, 0.1, 0.45)))["verts"]
        bmesh.ops.reverse_faces(part, faces=list({face for vert in inside for face in vert.link_faces}))
        detail = from_bm("Hollow detail", part, Matrix.Translation((0.0, 0.0, 1.0 if on_tank else 0.5)))
        status, facts = run(target, detail, conform=False)
        check(f"an_inward_cavity_is_part_of_the_joined_solid_{on_tank}",
              status == {'FINISHED'} and facts.get("shells_after") == 2 and facts.get("solid_shells_after") == 1 and
              facts.get("non_manifold_after") == 0, facts=facts)

    fresh()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=4.0)
    inner = bmesh.ops.create_cube(bm, size=2.0)["verts"]
    bmesh.ops.reverse_faces(bm, faces=list({face for vert in inner for face in vert.link_faces}))
    target = from_bm("Solid with an inner room", bm)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.8)
    inner = bmesh.ops.create_cube(bm, size=0.18, matrix=Matrix.Translation((0, 0, 0.18)))["verts"]
    bmesh.ops.reverse_faces(bm, faces=list({face for vert in inner for face in vert.link_faces}))
    source = from_bm("Hollow insert on the inside wall", bm, Matrix.Translation((0.14, -0.11, -0.8)))
    status, facts = run(target, source, conform=False)
    check("new_cavity_belongs_to_the_solid_with_a_mixed_void_wall", status == {'FINISHED'} and
          facts.get("shells_before") == 2 and facts.get("shells_after") == 3 and facts.get("solid_shells_after") == 1,
          expected_shells=(2, 3, 1), status=sorted(status), facts=facts)


def evaluated_detail():
    fresh()
    target = plate()
    part = from_bm("Generated detail", bmesh.new(), Matrix.Translation((0, 0, 0.5)))
    group = bpy.data.node_groups.new("Generate a detail", 'GeometryNodeTree')
    group.interface.new_socket(name="Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    cube = group.nodes.new('GeometryNodeMeshCube')
    cube.inputs["Size"].default_value = (0.4, 0.35, 0.2)
    output = group.nodes.new('NodeGroupOutput')
    group.links.new(cube.outputs["Mesh"], output.inputs["Geometry"])
    part.modifiers.new("Generate", 'NODES').node_group = group
    check("the_source_mesh_is_empty_before_evaluation", not part.data.polygons)
    status, facts = run(target, part, conform=False)
    check("a_nonempty_evaluated_detail_is_admitted", status == {'FINISHED'} and facts.get("detail_vertices") == 8,
          facts=facts)


def sharp_fans():
    fresh()
    target = plate()
    sharp = target.data.attributes.new("sharp_edge", 'BOOLEAN', 'EDGE')
    sharp.data.foreach_set("value", [True] * len(target.data.edges))
    for face in target.data.polygons:
        face.use_smooth = True
    target.data.materials.append(bpy.data.materials.new("Plate material"))
    detail = box_detail("Across a sharp edge", Matrix.Translation((0.0, 0.97, 0.46)))
    detail.data.materials.append(bpy.data.materials.new("Detail material"))
    status, facts = run(target, detail, conform=False, blend=0.2)
    mesh = target.data
    at_edge = {}
    for face in mesh.polygons:
        if face.material_index != 0 or not (face.normal.z > 0.9 or face.normal.y > 0.9):
            continue
        for corner in face.loop_indices:
            vertex = mesh.loops[corner].vertex_index
            co = mesh.vertices[vertex].co
            if abs(co.y - 1.0) < 1e-5 and abs(co.z - 0.5) < 1e-5 and abs(co.x) < 0.21:
                direction = "top" if face.normal.z > 0.9 else "side"
                at_edge.setdefault(vertex, {})[direction] = mesh.corner_normals[corner].vector.dot(face.normal)
    paired = [samples for samples in at_edge.values() if len(samples) == 2]
    check("the_two_target_fans_at_a_seam_vertex_keep_distinct_normals",
          status == {'FINISHED'} and bool(paired) and all(min(samples.values()) > 0.999 for samples in paired),
          facts=facts, paired=paired)


REPORT = "results.json"   # What finish() writes in this suite's own ANGELO_QA_DIR (the manifest reads it).
if __name__ == "__main__":
    finish((materials, loose_and_bound, lost_binding, exact_point_identity, disposition, source_scope, conformance,
            exact_operands, source_users, occupied_footprints, split_boundary, rounded_oblique_perimeters,
            cavity, cavity_winding, evaluated_detail, sharp_fans, lambda: curved_targets(check, run, fresh),
            authored_data, changes_during_exact, operand_admission, retained_sources, reflected_and_open_parts,
            topology_and_sheet, protected_fans_and_containment, guide_and_timings, *visibility_cases, inner_shells, cut_sheet,
            *(lambda case=case: case(check, run, fresh) for case in shaped_cases)))
    assert report["success"], report.get("error") or sorted(n for n, passed in report["checks"].items() if not passed)
