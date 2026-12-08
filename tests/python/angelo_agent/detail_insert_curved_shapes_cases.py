# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail with Follow Surface on curved targets, for detail shapes and placements other than one box whose
origin sits at its base: a detail whose transforms were applied (its origin left at the world origin), one whose
origin floats above it, a detail of several disjoint pieces, and targets whose modifiers change only shading.

The release film's failures (a box with Location applied on a lying cylinder or sphere top, and a vent of five or six
slats on a lying cylinder) were the development set; every case here is held out: other targets, piece counts,
layouts and modifiers. Each joining case must leave the seam on the opening surface and every inserted vertex near
the authored placement; the refusing cases must leave the target unchanged."""

import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

from detail_insert_curved_cases import (SINK, SIZE, _cylinder, _icosphere, _object, _place, _rounded_cube,
                                        _seam_measurements)


def _bake_location(detail):
    """Apply the detail's location to its mesh, as Apply Location does: its origin goes to the world origin, its local
    Z still out of the surface."""
    detail.data.transform(Matrix.Translation(detail.rotation_quaternion.inverted() @ detail.location))
    detail.location = (0.0, 0.0, 0.0)


def _bake_all(detail):
    """Apply location and rotation, as Apply All Transforms does: its local Z is now the world's, whatever the surface."""
    detail.data.transform(Matrix.LocRotScale(detail.location, detail.rotation_quaternion, None))
    detail.location = (0.0, 0.0, 0.0)
    detail.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)


def _raise_origin(detail, lift=0.3):
    """Move the detail's origin ``lift`` above it along its own Z, leaving the mesh where it was."""
    detail.data.transform(Matrix.Translation((0.0, 0.0, -lift)))
    detail.location = detail.location + detail.rotation_quaternion @ Vector((0.0, 0.0, lift))


def _split(detail, columns=3, rows=2):
    """Replace the detail's box with ``columns`` x ``rows`` disjoint blocks spread over the same footprint."""
    bm = bmesh.new()
    width, depth = SIZE[0] / (2 * columns - 1), SIZE[1] / (2 * rows - 1)
    for i in range(columns):
        for j in range(rows):
            offset = (-SIZE[0] / 2 + width * (2 * i + 0.5), -SIZE[1] / 2 + depth * (2 * j + 0.5), 0.0)
            bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(offset) @
                                  Matrix.Diagonal((width, depth, SIZE[2], 1.0)))
    bm.to_mesh(detail.data)
    bm.free()


def _old_surface(target, matrix):
    triangles = []
    for face in target.data.polygons:
        v = face.vertices[:]
        triangles += [v] if len(v) != 4 else [(v[0], v[1], v[2]), (v[0], v[2], v[3]), (v[0], v[1], v[3]),
                                              (v[1], v[2], v[3])]
    return BVHTree.FromPolygons([matrix @ vert.co for vert in target.data.vertices], triangles)


def _joins(check, run, name, target, matrix, detail, intended, may_refuse=False):
    """Join on the surface where the detail stands; with ``may_refuse``, a refusal that leaves the target unchanged
    is the other correct outcome, and a join anywhere else is the failure."""
    material = bpy.data.materials.new("Shaped detail marker")
    detail.data.materials.append(material)
    old = _old_surface(target, matrix)
    before = len(target.data.polygons)
    status, facts = run(target, detail)
    errors, distances = _seam_measurements(target, material, old, intended)
    joined = (status == {'FINISHED'} and facts.get("shells_after") == facts.get("shells_before") and
              bool(errors) and max(errors) < 1e-5 and bool(distances) and max(distances) < Vector(SIZE).length)
    refused = may_refuse and status == {'CANCELLED'} and len(target.data.polygons) == before
    label = "joins_where_it_stands_or_refuses" if may_refuse else "joins_following_the_surface"
    check(f"shaped_{name}_{label}", joined or refused, status=sorted(status), facts=facts,
          seam_count=len(errors), max_seam_distance=max(errors, default=None),
          max_insert_distance=max(distances, default=None))


def shaped_details(check, run, fresh):
    diagonal = Euler((0.0, math.radians(45), math.radians(30)))
    targets = (
        ("icosphere", _icosphere, Euler(), (1, 1, 1)),
        ("cylinder_diagonal", lambda: _cylinder('NGON', radius=0.7), diagonal, None),
        ("rounded_cube", _rounded_cube, Euler(), (1, 0.6, 0.8)),
    )
    shapes = (   # (name, reshape, whether a refusal is also correct)
        ("location_applied", _bake_location, False),
        ("origin_above", _raise_origin, False),
        ("six_pieces", _split, False),
        ("four_pieces_location_applied", lambda detail: (_split(detail, 2, 2), _bake_location(detail)), False),
        # Its local Z no longer points out of the surface: never a join away from where it stands (through the
        # target onto its far side, when it stood on the underside).
        ("all_applied", _bake_all, True),
    )
    for target_name, make, rotation, direction in targets:
        for shape_name, shape, may_refuse in shapes:
            fresh()
            target = _object("Shaped target", make(), rotation=rotation)
            matrix = rotation.to_matrix().to_4x4()
            if direction is None:
                direction = (matrix.to_3x3() @ Vector((0.0, 0.0, 1.0))).orthogonal()
            detail = _place(target, matrix, direction)
            intended = detail.location.copy()
            shape(detail)
            _joins(check, run, f"{shape_name}_on_{target_name}", target, matrix, detail, intended, may_refuse)


def _cube_target():
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    return _object("Block", bm)


def base_plane_and_pieces(check, run, fresh):
    """A detail its own base plane crosses keeps that plane as the base (a peg authored half below its origin
    sinks half), and a piece hanging off the target's edge refuses the whole detail."""
    fresh()
    target = _cube_target()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((*SIZE, 1.0)))
    detail = _object("Half-sunk peg", bm, location=(0.1, -0.05, 0.5))
    status, facts = run(target, detail)
    top = max(vert.co.z for vert in target.data.vertices)
    check("a_detail_crossing_its_base_plane_keeps_it_as_the_base",
          status == {'FINISHED'} and 0.5 + SIZE[2] / 2 - 0.01 < top < 0.5 + SIZE[2] / 2 + 0.001,
          status=sorted(status), top=top, facts=facts)

    fresh()
    target = _cube_target()
    detail = _object("Overhanging pieces", bmesh.new(), location=(0.0, 0.0, 0.5 + SIZE[2] / 2 - SINK))
    _split(detail, 3, 1)
    detail.location.x = 0.5 - SIZE[0] / 6   # The last block lies wholly past the top's edge.
    before = len(target.data.polygons)
    status, facts = run(target, detail)
    check("a_piece_off_the_surface_refuses_the_whole_detail",
          status == {'CANCELLED'} and len(target.data.polygons) == before, status=sorted(status), facts=facts)


def facing_into_the_target(check, run, fresh):
    """A detail on a panel's underside with its local Z into the panel (partly embedded through the underside, just
    below it, or under a thin panel whose top lies within the detail's height) never joins on the panel's far side:
    it refuses and leaves the panel as it was. The same stud standing on the thin panel's top joins."""
    for name, thickness, height in (("partly_embedded", 0.25, 0.015625), ("just_below", 0.25, -0.07),
                                    ("thin_panel_partly_embedded", 0.0703125, 0.015625),
                                    ("thin_panel_on_top_control", 0.0703125, 0.0703125)):
        fresh()
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, thickness / 2)) @
                              Matrix.Diagonal((2.0, 2.0, thickness, 1.0)))
        target = _object("Panel", bm)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=0.125)
        detail = _object("Stud", bm, location=(0.1, -0.2, height))
        before = len(target.data.polygons)
        status, facts = run(target, detail)
        if name.endswith("_control"):   # Standing on the panel's top, its Z out of it: it joins.
            check(f"a_detail_on_the_{name}_joins", status == {'FINISHED'}, status=sorted(status), facts=facts)
            continue
        check(f"a_detail_facing_into_the_target_{name}_refuses", status == {'CANCELLED'} and
              len(target.data.polygons) == before, status=sorted(status), facts=facts)


def pocket_under_the_footprint(check, run, fresh):
    """A slab whose underside has a recess reaching almost to the detail's base, under the detail's footprint but
    between its vertex casts: a pocket inside it (review round 14) and a slot crossing it whose corners all lie
    outside the footprint while the footprint's corners lie outside the slot (round 15). The nearer back face over
    the recess means the detail stands on the far side, so it refuses rather than joining on the slab's top."""
    for name, (cx, cy, sx, sy) in (("pocket", (0.0, 0.0, 0.2, 0.2)), ("crossing_slot", (0.0, 0.12, 1.5, 0.06))):
        _recessed_slab_case(check, run, fresh, name, cx, cy, sx, sy)


def _recessed_slab_case(check, run, fresh, name, cx, cy, sx, sy):
    fresh()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, -0.01)) @
                          Matrix.Diagonal((2.0, 2.0, 0.14, 1.0)))
    target = _object("Recessed slab", bm)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((cx, cy, -0.048)) @
                          Matrix.Diagonal((sx, sy, 0.104, 1.0)))
    pocket = _object("Pocket", bm)
    cut = target.modifiers.new("Pocket", 'BOOLEAN')
    cut.operation, cut.solver, cut.object = 'DIFFERENCE', 'EXACT', pocket
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(target.evaluated_get(depsgraph), depsgraph=depsgraph)
    target.modifiers.remove(cut)
    target.data = mesh
    bpy.data.objects.remove(pocket, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, 0.015)) @
                          Matrix.Diagonal((0.4, 0.4, 0.03, 1.0)))
    detail = _object("Plate over the pocket", bm)
    before = len(target.data.polygons)
    status, facts = run(target, detail)
    check(f"a_detail_over_a_recessed_underside_{name}_refuses", status == {'CANCELLED'} and
          len(target.data.polygons) == before, status=sorted(status), facts=facts)


def _node_group(obj, extra):
    """A node group made by script that passes the geometry through ``extra`` (a node idname or None) and sets
    smooth shading; ``extra == "OUTPUT"`` adds a vector output instead, bindable to an attribute."""
    tree = bpy.data.node_groups.new("Group " + str(extra), 'GeometryNodeTree')
    tree.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    group_in, group_out = tree.nodes.new('NodeGroupInput'), tree.nodes.new('NodeGroupOutput')
    smooth = tree.nodes.new('GeometryNodeSetShadeSmooth')
    tree.links.new(group_in.outputs[0], smooth.inputs["Geometry"])
    last = smooth.outputs["Geometry"]
    if extra == "OUTPUT":
        tree.interface.new_socket("Moved", in_out='OUTPUT', socket_type='NodeSocketVector')
        tree.links.new(tree.nodes.new('GeometryNodeInputPosition').outputs[0], group_out.inputs[1])
    elif extra == 'GeometryNodeIsViewport':
        switch = tree.nodes.new('GeometryNodeSwitch')
        switch.input_type = 'GEOMETRY'
        tree.links.new(tree.nodes.new(extra).outputs[0], switch.inputs[0])
        tree.links.new(last, switch.inputs[1])
        tree.links.new(last, switch.inputs[2])
        last = switch.outputs[0]
    elif extra is not None:   # Delete Geometry, inert on the opening mesh (its selection is false).
        node = tree.nodes.new(extra)
        tree.links.new(last, node.inputs["Geometry"])
        node.inputs["Selection"].default_value = False
        last = node.outputs["Geometry"]
    tree.links.new(last, group_out.inputs[0])
    obj.modifiers.new(tree.name, 'NODES').node_group = tree


def _shade_smooth_nodes(obj):
    _node_group(obj, None)


def shading_modifiers(check, run, fresh):
    """A target whose modifiers change only its shading joins; one whose modifiers move or add geometry refuses."""
    cases = (
        ("weighted_normal", lambda obj: obj.modifiers.new("Weighted", 'WEIGHTED_NORMAL'), True),
        ("shading_node_group", _shade_smooth_nodes, True),
        ("displace", lambda obj: setattr(obj.modifiers.new("Displace", 'DISPLACE'), "strength", 0.05), False),
        ("edge_split", lambda obj: obj.modifiers.new("Split", 'EDGE_SPLIT'), False),
        ("normal_edit", lambda obj: obj.modifiers.new("Normals", 'NORMAL_EDIT'), False),
        ("inert_delete_geometry_group", lambda obj: _node_group(obj, 'GeometryNodeDeleteGeometry'), False),
        ("is_viewport_group", lambda obj: _node_group(obj, 'GeometryNodeIsViewport'), False),
        ("group_with_an_attribute_output", lambda obj: _node_group(obj, "OUTPUT"), False),
    )
    for name, add, joins in cases:
        fresh()
        target = _object("Modified target", _icosphere(), smooth=True)
        add(target)
        matrix = Matrix()
        detail = _place(target, matrix, (0.2, -1, 0.4))
        if joins:
            _joins(check, run, f"target_with_{name}", target, matrix, detail, detail.location.copy())
            continue
        before = len(target.data.polygons)
        status, facts = run(target, detail)
        check(f"a_target_with_{name}_refuses", status == {'CANCELLED'} and len(target.data.polygons) == before,
              status=sorted(status), facts=facts)


CASES = (shaped_details, base_plane_and_pieces, facing_into_the_target, pocket_under_the_footprint,
         shading_modifiers)
