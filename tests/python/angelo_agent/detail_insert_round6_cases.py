# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail transaction, admission, authored data, conformance and solid validation cases."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from math import cos, pi, sin
from time import perf_counter
from unittest.mock import patch

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from angelo_agent import detail_insert as insert, edit_tool_hold
from angelo_agent.bevel_edit_revision import mesh_revision
from angelo_agent.detail_insert_mesh import _same_fan
from angelo_agent.detail_insert_surface import Patch, SurfaceTriangle
from angelo_agent.detail_insert_validation import _encloses, _shell_triangles, topology
from angelo_agent.live_target import scene_ref, view_layer_ref
from detail_insert_round4_cases import _annulus
from test_blender_detail_insert import _assert_cancelled, box_detail, button_detail, check, from_bm, fresh, run


def _box(bm, low, high):
    size = tuple(b - a for a, b in zip(low, high))
    center = tuple((a + b) / 2 for a, b in zip(low, high))
    return bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(center) @ Matrix.Diagonal((*size, 1)))


def _block(name, low, high):
    bm = bmesh.new()
    _box(bm, low, high)
    return from_bm(name, bm)


def _plate():
    return _block("Surface", (-1, -1, -0.5), (1, 1, 0.5))


def _detail(name="Detail", location=(0.12, -0.1, 0.46)):
    return box_detail(name, Matrix.Translation(location))


def changes_during_exact():
    for change in ("mesh replacement", "vertex edit", "source placement"):
        fresh()
        target, source = _plate(), _detail()
        spare = _block("Replacement", (-2, -1, -1), (1, 1, 0.5))
        bpy.context.view_layer.update()
        document_data = bpy.data
        scene, layer = scene_ref(bpy.context.scene), view_layer_ref(bpy.context.view_layer)
        original, replacement, detail_mesh = target.data, spare.data, source.data
        opening, untouched, original_detail = map(mesh_revision, (original, replacement, detail_mesh))
        checked, fired, foreign_mesh, unexpected_scene = [], [], [], []
        real_evaluate = insert._evaluate_union

        @edit_tool_hold.guarded
        def edit_foreign_mesh(current, _graph):
            if current != scene():
                unexpected_scene.append(current.name)
                return
            if fired:
                return
            fired.append(change)
            if change == "mesh replacement":
                target.data = replacement
            elif change == "vertex edit":
                vertex = min(original.vertices, key=lambda v: tuple(v.co))
                vertex.co.y -= 0.125
                original.update()
                foreign_mesh.append(mesh_revision(original))
            else:
                source.location.z += 0.125

        def evaluate(holder, stage):
            checked.append(stage != scene() and holder not in scene().objects[:] and
                           holder not in document_data.objects[:])
            handlers = bpy.app.handlers.depsgraph_update_post
            handlers.append(edit_foreign_mesh)
            try:
                joined = real_evaluate(holder, stage)
                with bpy.context.temp_override(blend_data=document_data, scene=scene(), view_layer=layer()):
                    target.update_tag(refresh={'OBJECT'})
                    layer().update()   # A real document handler runs while the candidate is still staged.
                return joined
            finally:
                handlers.remove(edit_foreign_mesh)

        with patch.object(insert, "_evaluate_union", side_effect=evaluate):
            status, facts = run(target, source, conform=False)
        preserved = (mesh_revision(original) == (foreign_mesh[0] if foreign_mesh else opening) and
                     mesh_revision(replacement) == untouched and mesh_revision(detail_mesh) == original_detail and
                     bpy.data.objects.get(source.name) == source and target.data == (
                         replacement if change == "mesh replacement" else original))
        check("private_union_checks_" + change.replace(" ", "_"),
              status == {'CANCELLED'} and not facts and checked == [True] and fired == [change] and preserved and
              not unexpected_scene, expected="one live handler edit, private operands, no target write or source removal",
              status=sorted(status), staged_only=checked, live_handler=fired, private_handler=unexpected_scene,
              preserved=preserved, facts=facts)


def authored_data():
    for angular in (False, True):
        fresh()
        target = _plate() if not angular else _block("Deep surface", (-2, -0.8, -1), (2, 0.8, 0.5))
        source = _detail()
        mesh = target.data
        paint = mesh.attributes.new("Batch number", 'INT', 'FACE')
        paint.data.foreach_set("value", [13 + p.index for p in mesh.polygons])
        uv = mesh.uv_layers.new(name="Original UV")
        for loop in mesh.loops:
            uv.uv[loop.index].vector = ((loop.index + 1) / 32, (loop.index + 2) / 32)
        group = target.vertex_groups.new(name="Anchor weights")
        for vertex in mesh.vertices:
            group.add([vertex.index], (vertex.index + 1) / 16, 'REPLACE')

        def distant_values():
            face = min(mesh.polygons, key=lambda p: p.center.z)
            tag = mesh.attributes["Batch number"].data[face.index].value
            coords = {tuple(mesh.vertices[mesh.loops[i].vertex_index].co):
                      tuple(mesh.uv_layers["Original UV"].uv[i].vector) for i in face.loop_indices}
            weights = {tuple(v.co): tuple((g.group, g.weight) for g in v.groups)
                       for v in mesh.vertices if tuple(v.co) in coords}
            return tag, coords, weights

        expected = distant_values()
        status, facts = run(target, source, conform=False)
        observed = distant_values()
        check(f"distant_authored_face_corner_and_point_values_{angular}",
              status == {'FINISHED'} and observed == expected,
              expected=repr(expected), observed=repr(observed), status=sorted(status), facts=facts)

    for domain in ('FACE', 'CORNER'):
        fresh()
        target, source = _plate(), _detail()
        target.data.attributes.new("Inspector label", 'STRING', domain).data[0].value = b"outside seam"
        _assert_cancelled(f"strings_refuse_before_union_{domain}", target, source, insert.STRINGS, conform=False)
        check(f"string_value_preserved_{domain}", target.data.attributes["Inspector label"].data[0].value == b"outside seam",
              expected="outside seam", observed=target.data.attributes["Inspector label"].data[0].value)

    for operand_domain, operand_type in (('POINT', 'FLOAT'), ('FACE', 'FLOAT_VECTOR')):
        fresh()
        target, source = _plate(), _detail()
        target.data.attributes.new("Paint zone", 'FLOAT', 'FACE').data[0].value = 0.75
        source.data.attributes.new("Paint zone", operand_type, operand_domain)
        _assert_cancelled(f"attribute_conflict_{operand_domain}_{operand_type}", target, source,
                          insert.ATTRIBUTE_CONFLICT, conform=False)

    for levels in (1, 2):
        fresh()
        target, source = _plate(), _detail()
        bpy.context.view_layer.update()
        bpy.context.view_layer.objects.active = target
        mod = target.modifiers.new("Native sculpt data", 'MULTIRES')
        for _ in range(levels):
            assert bpy.ops.object.multires_subdivide(modifier=mod.name, mode='SIMPLE') == {'FINISHED'}
        grids = target.angelo_bevel_edit_has_displacement()
        _assert_cancelled(f"stored_multires_preflight_{levels}", target, source, insert.GRIDS, conform=False)
        check(f"native_grids_survive_refusal_{levels}", grids and target.angelo_bevel_edit_has_displacement() and
              mod.total_levels == levels, expected_levels=levels, observed_levels=mod.total_levels,
              grids_before=grids, grids_after=target.angelo_bevel_edit_has_displacement())


def operand_admission():
    for restricted in ("excluded collection", "other scene"):
        fresh()
        target, source = _plate(), _detail()
        scene = bpy.context.scene
        scene.collection.objects.unlink(source)
        if restricted == "excluded collection":
            owner = bpy.data.collections.new("Excluded detailing")
            scene.collection.children.link(owner)
            owner.objects.link(source)
            bpy.context.view_layer.layer_collection.children[owner.name].exclude = True
            cleanup = bpy.data.collections.remove
        else:
            owner = bpy.data.scenes.new("Other detailing scene")
            owner.collection.objects.link(source)
            cleanup = bpy.data.scenes.remove
        try:
            opening = source.matrix_world.copy()
            source.location.x += 8.0
            bpy.context.view_layer.update()
            stale = opening == source.matrix_world and source.location.x > 7.0
            check("by_name_stale_" + restricted.replace(" ", "_"), stale,
                  expected="unchanged matrix after moving a source outside the layer", local=list(source.location),
                  evaluated_matrix=[list(row) for row in source.matrix_world])
            # Exclusion names the collection to include (detail_insert_visibility_cases.py covers the fields).
            _assert_cancelled("by_name_refuses_" + restricted.replace(" ", "_"), target, source,
                              insert.EXCLUDED if restricted == "excluded collection" else insert.NOT_EVALUATED,
                              detail=source.name, conform=False)
        finally:
            cleanup(owner)

    for component in ('Instances', 'Curve'):
        fresh()
        target, source = _plate(), _detail()
        group = bpy.data.node_groups.new("Mesh and second component", 'GeometryNodeTree')
        for direction in ('INPUT', 'OUTPUT'):
            group.interface.new_socket(name="Geometry", in_out=direction, socket_type='NodeSocketGeometry')
        nodes, links = group.nodes, group.links
        start, end, join = (nodes.new(name) for name in ('NodeGroupInput', 'NodeGroupOutput', 'GeometryNodeJoinGeometry'))
        links.new(start.outputs["Geometry"], join.inputs["Geometry"])
        if component == 'Instances':
            point = nodes.new('GeometryNodeMeshLine')
            point.inputs["Count"].default_value = 1
            instance = nodes.new('GeometryNodeInstanceOnPoints')
            links.new(point.outputs["Mesh"], instance.inputs["Points"])
            links.new(start.outputs["Geometry"], instance.inputs["Instance"])
            links.new(instance.outputs["Instances"], join.inputs["Geometry"])
        else:
            curve = nodes.new('GeometryNodeCurvePrimitiveLine')
            links.new(curve.outputs["Curve"], join.inputs["Geometry"])
        links.new(join.outputs["Geometry"], end.inputs["Geometry"])
        source.modifiers.new("Mixed output", 'NODES').node_group = group
        _assert_cancelled(f"evaluated_mesh_plus_{component.lower()}_refuses", target, source, insert.MIXED_GEOMETRY)

    for modifier in ('SOLIDIFY', 'ARMATURE'):
        fresh()
        target, source = _plate(), _detail()
        target.modifiers.new("Surface evaluation", modifier)
        _assert_cancelled(f"base_mesh_refuses_active_{modifier.lower()}", target, source, insert.MODIFIED)


def retained_sources():
    for policy in ("outside scene", "asset", "fake user"):
        fresh()
        target, source = _plate(), _detail()
        collection = bpy.data.collections.new("Retained detail collection")
        collection.objects.link(source)
        if policy != "outside scene":
            bpy.context.scene.collection.children.link(collection)
        if policy == "asset":
            collection.asset_mark()
        if policy == "fake user":
            collection.use_fake_user = True
        _assert_cancelled("deletion_requires_keep_for_" + policy.replace(" ", "_"), target, source,
                          insert.KEEP_REQUIRED, conform=False)
        status, facts = run(target, source, keep_detail=True, conform=False)
        check("keep_preserves_" + policy.replace(" ", "_"), status == {'FINISHED'} and
              collection.objects.get(source.name) == source and source.hide_get() and not source.hide_render,
              expected="retained membership, viewport hide in this layer, still render-visible", status=sorted(status),
              retained=source.name in collection.objects, viewport_hidden=source.hide_get(), render_hidden=source.hide_render,
              facts=facts)
        bpy.data.collections.remove(collection)

    for offset in ((0.5, 0, 0.6), (0.2, 0.3, 0.7)):
        fresh()
        target = _plate()
        source = bpy.data.objects.new("Linked detail", target.data)
        bpy.context.scene.collection.objects.link(source)
        source.location = offset
        _assert_cancelled(f"keep_refuses_target_mesh_alias_{offset[2]}", target, source, insert.SHARED_SOURCE,
                          conform=False, keep_detail=True)


def reflected_and_open_parts():
    for follow in (False, True):
        for reflected, varied in (("detail", False), ("target", True), ("both", True)):
            fresh()
            target = _plate()
            source = (_detail() if not varied else
                      _block("Oblong detail", (0.04, -0.19, 0), (0.23, 0.15, 0.17)))
            if varied:
                source.location.z = 0.46
            if reflected in {"detail", "both"}:
                source.scale.x = -1
            if reflected in {"target", "both"}:
                target.scale.y = -1
            source.data.materials.append(bpy.data.materials.new("Reflected insert material"))
            uv = source.data.uv_layers.new(name="Reflection UV")
            for face in source.data.polygons:
                if face.normal.z > 0.9:
                    for i in face.loop_indices:
                        v = source.data.vertices[source.data.loops[i].vertex_index].co
                        uv.uv[i].vector = (v.x, v.y)
            bpy.context.view_layer.update()
            forward = source.matrix_world.copy()
            status, facts = run(target, source, conform=follow)
            inverse = forward.inverted() @ target.matrix_world
            mesh = target.data
            layer = mesh.uv_layers.get("Reflection UV")
            corners = [(inverse @ mesh.vertices[mesh.loops[i].vertex_index].co, layer.uv[i].vector)
                       for face in mesh.polygons if layer is not None and face.center.z > 0.52 and face.normal.z > 0.9
                       for i in face.loop_indices]
            uv_error = max((abs(p.x - value.x) + abs(p.y - value.y) for p, value in corners), default=1.0)
            check(f"reflected_{reflected}_follow_{follow}", status == {'FINISHED'} and uv_error < 1e-5 and
                  facts.get("volume_after", 0) > facts.get("volume_before", 0),
                  expected="outward joined solid with reflected top corner coordinates and UVs paired",
                  status=sorted(status), checked_corners=len(corners), uv_error=uv_error, facts=facts)

    for openings in ("upper face", "upper side"):
        fresh()
        target, source = _plate(), button_detail("Open kit part", Matrix.Translation((0, 0, 0.46)))
        bm = bmesh.new()
        bm.from_mesh(source.data)
        outer = (max(bm.faces, key=lambda f: f.normal.z) if openings == "upper face" else
                 max(bm.faces, key=lambda f: (f.normal.x, f.calc_center_median().z)))
        bm.faces.remove(outer)
        bm.to_mesh(source.data)
        bm.free()
        _assert_cancelled("sealing_refuses_" + openings.replace(" ", "_"), target, source, insert.OPEN_RIM, conform=False)

    fresh()
    target = _plate()
    bm = bmesh.new()
    for x in (-0.52, 0.42):
        solid = _box(bm, (x - 0.14, -0.18, 0), (x + 0.14, 0.18, 0.65))
        base = [f for f in bm.faces if all(v in solid["verts"] and v.co.z == 0 for v in f.verts)]
        bmesh.ops.delete(bm, geom=base, context='FACES_ONLY')
    old = set(bm.faces)
    cavity_low, cavity_high = (-0.60, -0.08, 0.53), (-0.44, 0.08, 0.60)
    _box(bm, cavity_low, cavity_high)
    bmesh.ops.reverse_faces(bm, faces=[face for face in bm.faces if face not in old], flip_multires=False)
    source = from_bm("Two base rims and an authored cavity", bm)
    status, facts = run(target, source, conform=False)
    check("base_rims_seal_separately_and_keep_inward_cavity", status == {'FINISHED'} and
          facts.get("sealed_loops") == 2 and facts.get("shells_after") == 2 and facts.get("solid_shells_after") == 1,
          expected="two sealed rims, one exterior and one cavity", status=sorted(status), facts=facts)


def topology_and_sheet():
    # Two overlapping rim sections of a rising spiral are reached within the same footprint.
    for turns in (1.3, 1.7):
        fresh()
        bm = bmesh.new()
        steps = 26
        rim = []
        for i in range(steps + 1):
            angle = turns * 2 * pi * i / steps
            rim.append([bm.verts.new((r * cos(angle), r * sin(angle), 0.24 * i / steps)) for r in (0.16, 0.58)])
        for (a, b), (c, d) in zip(rim, rim[1:]):
            bm.faces.new((a, b, d, c))
        target = from_bm("Overlapping spiral ramp", bm)
        source = _annulus("Footprint over the spiral", 32, 0.21, 0.46, 0, 0.12,
                          Matrix.Translation((0, 0, 0.09)))
        with patch.object(insert, "_evaluate_union", wraps=insert._evaluate_union) as evaluate:
            _assert_cancelled(f"spiral_inside_footprint_refuses_{turns}", target, source, insert.OFF_SURFACE)
        check(f"overlapping_reached_spiral_cells_never_reach_exact_{turns}", evaluate.call_count == 0,
              expected=0, observed=evaluate.call_count)

    for rise in (0.4, 1.15):
        bm = bmesh.new()
        try:
            verts = [bm.verts.new(co) for co in ((0, 0, 0), (8, 0, 0), (8, 8, rise), (0, 8, 0), (4, 9, rise))]
            face = bm.faces.new((verts[0], verts[1], verts[2], verts[4], verts[3]))
            bm.normal_update()
            bm.faces.index_update()
            loops = bm.calc_loop_triangles()[0]
            xyz = [tuple(loop.vert.co) for loop in loops]
            if (Vector(xyz[1]) - Vector(xyz[0])).cross(Vector(xyz[2]) - Vector(xyz[0])).z < 0:
                xyz.reverse()
            xy = tuple(p[:2] for p in xyz)
            triangle = SurfaceTriangle(face.index + 1, (), xy, tuple(p[2] for p in xyz), None)
            cell = tuple(xy[0] if i == 0 else tuple((a + b) / 2 for a, b in zip(xy[0], xy[i])) for i in range(3))
            proof = Patch(np.identity(3), np.zeros(3), {triangle.face: [(triangle, cell)]})
            outside_xy = tuple((3 * x + y) / 4 for x, y in zip(xy[1], xy[2]))
            end = bm.verts.new((*outside_xy, triangle.height(outside_xy)))
            start = bm.verts.new(xyz[0])
            seam = bm.edges.new((start, end))
            observed = proof.covers(triangle.face, seam)
            check(f"seam_cannot_leave_the_reached_cell_of_a_warped_ngon_{rise}", not observed,
                  expected="the same face ID cannot authorize a seam beyond its cell", observed=observed)
        finally:
            bm.free()

    fresh()
    bm = bmesh.new()
    _box(bm, (-1, -1, -0.5), (1, 1, 0.5))
    _box(bm, (0.25, 0.25, 0.75), (0.55, 0.65, 1.1))
    source = _block("Touches the second shell at one point", (-0.25, -0.25, 0.4), (0.25, 0.25, 0.75))
    target = from_bm("Main surface with another shell", bm)
    _assert_cancelled("rejects_union_with_pinched_fan", target, source, insert.TOPOLOGY_CHANGED, conform=False)

    for offset in (4.0, 6.0):
        fresh()
        bm = bmesh.new()
        _box(bm, (-1, -1, -0.5), (1, 1, 0.5))
        _box(bm, (offset, -0.5, -0.5), (offset + 1.4, 0.5, 0.5))
        _box(bm, (offset + 1.1, -0.25, -0.25), (offset + 2.3, 0.65, 0.65))
        target, source = from_bm("Surface with remote overlapping shells", bm), _detail()

        def remote_faces():
            mesh = target.data
            return sorted(sorted(tuple(mesh.vertices[i].co) for i in face.vertices) for face in mesh.polygons
                          if face.center.x > 2.0)

        expected = remote_faces()
        source_name = source.name
        opening = mesh_revision(target.data)
        status, facts = run(target, source, conform=False)
        observed = remote_faces()
        unchanged_on_refusal = status != {'CANCELLED'} or (
            mesh_revision(target.data) == opening and source_name in bpy.data.objects)
        check(f"remote_overlap_is_never_rewritten_{offset}", len(expected) == 12 and observed == expected and
              unchanged_on_refusal, expected_faces=expected, observed_faces=observed, status=sorted(status), facts=facts)


def protected_fans_and_containment():
    for axis in (0, 1):
        fresh()
        target = _plate()
        bm = bmesh.new()
        bm.from_mesh(target.data)
        bmesh.ops.poke(bm, faces=[max(bm.faces, key=lambda face: face.calc_center_median().z)])
        bm.to_mesh(target.data)
        bm.free()
        center = next(vertex for vertex in target.data.vertices if tuple(vertex.co) == (0, 0, 0.5))
        hook = target.modifiers.new("Single protected point", 'HOOK')
        hook.vertex_indices_set([center.index])
        low = [-0.21, -0.17, 0.36]
        low[axis] = 0.0   # The wall's edge with the top of the plate passes through the protected point.
        source = _block("A wall across the anchor", low, (0.31, 0.25, 0.82))
        _assert_cancelled(f"exact_intersection_cannot_inherit_a_hook_{axis}", target, source, insert.LOST_BINDING,
                          conform=False, keep_detail=True)

    # The face provenance check is independent of whether Exact happens to pick the target's point ID.
    for scale in (1.0, 0.125):
        original, result = bmesh.new(), bmesh.new()
        try:
            center = original.verts.new((0, 0, 0))
            original.faces.new((center, original.verts.new((scale, 0, 0)), original.verts.new((0, scale, 0))))
            original.faces.index_update()
            constructed = result.verts.new(center.co)
            result.faces.new((constructed, result.verts.new((scale, 0, 0)), result.verts.new((0, 0, scale))))
            result.faces.index_update()
            observed = [_same_fan(center, constructed, [origin]) for origin in (-1, 1)]
            check(f"protected_vertex_refuses_constructed_fan_{scale}", observed == [False, False],
                  expected=[False, False], observed=observed, shared_position=tuple(center.co))
        finally:
            original.free()
            result.free()

    for extent in (1.0, 2.5):
        bm = bmesh.new()
        try:
            _box(bm, (0, 0, 0), (extent, extent, extent))
            triangles, _, _ = _shell_triangles(topology(bm).shells[0])
            on_boundary = np.array((0.25 * extent, 0.3 * extent, extent))
            interior = on_boundary * np.array((1, 1, 0.5))
            observed = [bool(_encloses(triangles, p)) for p in (on_boundary, interior)]
            check(f"winding_refuses_triangle_interior_contact_{extent}", observed == [False, True],
                  expected=[False, True], observed=observed)
        finally:
            bm.free()


def guide_and_timings():
    for name, offset in (("world_origin", 0), ("far_target_local_x", 2**27)):
        fresh()
        target = _block("Wide surface", (offset - 1024, -4, -0.5), (offset + 1024, 4, 0.5))
        source = _block("Detail with a loose guide", (-32, -0.25, 0), (32, 0.25, 1.2))
        bm = bmesh.new()
        bm.from_mesh(source.data)
        bm.verts.new((0, 1024, 1))
        bm.to_mesh(source.data)
        bm.free()
        source.location = (offset, 0, 0.47)
        status, facts = run(target, source)
        high = max(v.co.z for v in target.data.vertices)
        check(f"unrelated_guide_and_coordinate_magnitude_do_not_change_cast_{name}", status == {'FINISHED'} and
              facts.get("seam_on_surface") and 0.5 < high < 1.2,
              expected="a shallow insert on the top face, loose guide excluded", status=sorted(status),
              observed_top=high, facts=facts)

    for family in ("tessellated plate", "many cavities"):
        fresh()
        bm = bmesh.new()
        if family == "tessellated plate":
            bmesh.ops.create_grid(bm, x_segments=40, y_segments=40, size=1)
            bmesh.ops.solidify(bm, geom=list(bm.faces), thickness=0.2)
            bm.normal_update()
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            source = _detail(location=(0.11, 0.06, 0.0))
            target = from_bm(family, bm)
        else:
            target = _plate()
            _box(bm, (-0.7, -0.6, 0), (0.7, 0.6, 0.8))
            exterior = set(bm.faces)
            for i in range(8):
                for j in range(6):
                    x, y = -0.6 + 0.15 * i, -0.5 + 0.15 * j
                    _box(bm, (x, y, 0.2), (x + 0.07, y + 0.07, 0.5))
            bmesh.ops.reverse_faces(bm, faces=[face for face in bm.faces if face not in exterior], flip_multires=False)
            source = from_bm("Dense cavity detail", bm, Matrix.Translation((0, 0, 0.46)))
        before_faces = len(target.data.polygons)
        start = perf_counter()
        status, facts = run(target, source)
        elapsed = 1000 * (perf_counter() - start)
        check("timing_" + family, status == {'FINISHED'}, expected="a completed insert with measured wall time",
              faces=before_faces, status=sorted(status), facts=facts, operator_ms=elapsed)
