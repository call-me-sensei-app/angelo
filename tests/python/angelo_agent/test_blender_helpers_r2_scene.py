# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Set Down, Place Origin and assembly-wide Quick Helpers regressions in Blender."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import time
import traceback
import tracemalloc
from types import SimpleNamespace
from unittest.mock import patch

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from angelo_agent import helpers_contact, helpers_ops, wrapped_op_snapshots  # noqa: E402
from test_blender_helpers import OUT, TOL, add, fresh, low_z, run, select, world  # noqa: E402
from test_blender_helpers_review import call, close, empty, matrices, mesh_object, move_to, names, refuses  # noqa: E402

REPORT = {"phase": "start", "success": False, "checks": {}, "timings": []}


def check(name, passed):
    REPORT["checks"][name] = bool(passed)


def side_contact_and_winding():
    fresh()
    wall = add("cube", "Flush box wall", (0, 0, 1.5), scale=(1, 2, 1.5))
    foot = add("cube", "Flush module", (1.5, 0, 0.5), scale=(0.5, 0.5, 0.5))
    check("shared_vertical_faces_do_not_lift_a_prop", call(bpy.ops.angelo.set_down, objects=names(foot))
          and abs(low_z(foot)) < TOL and wall.location.z == 1.5)

    fresh()
    mesh_object("Open vertical partition", [(0, -2, 0), (0, 2, 0), (0, 2, 6), (0, -2, 6)], [(0, 1, 2, 3)])
    plank = add("cube", "Board beside partition", (0.5, 0, 4), scale=(0.5, 0.75, 0.25))
    check("flush_open_sheet_does_not_catch_a_drop", call(bpy.ops.angelo.set_down, objects=names(plank))
          and abs(low_z(plank)) < TOL)

    for kind, scale in (("cube", (2, 2, 1)), ("cylinder", (1.5, 2, -1))):
        fresh()
        hull = add(kind, "Inward-wound enclosure", (0, 0, 2), scale=scale)
        hull.data.flip_normals()
        prop = add("ico_sphere", "Enclosed part", (0.24, -0.18, 1.9), radius=0.15)
        top = max(point.z for point in world(hull)[0])
        check("clearance_ignores_winding_of_" + kind, call(bpy.ops.angelo.set_down, objects=names(prop))
              and abs(low_z(prop) - top) < TOL)

    for kind, reverse_faces in (("cube", (0,)), ("cylinder", (1, 4, 7))):
        fresh()
        shell = add(kind, "Mixed-winding enclosure", (0, 0, 2), scale=(2, 1.5, 1))
        bm = bmesh.new()
        try:
            bm.from_mesh(shell.data)
            bm.faces.ensure_lookup_table()
            bmesh.ops.reverse_faces(bm, faces=[bm.faces[i] for i in reverse_faces])
            bm.to_mesh(shell.data)
        finally:
            bm.free()
        shell.data.update()
        prop = add("ico_sphere", "Inside mixed shell", (0.23, 0.05, 1.7), radius=0.12)
        top = max(point.z for point in world(shell)[0])
        check("closed_mixed_winding_" + kind, call(bpy.ops.angelo.set_down, objects=names(prop))
              and abs(low_z(prop) - top) < TOL)


def closed_component_nesting():
    for label, shells, center, rest in (
            ("overlap", ((-0.6, 2, 2), (0.6, 2, 2)), 2, 4),
            ("cavity", ((0, 3, 2), (0, 1, 1)), 2, 1),
            ("overlapping_cavities", ((0, 3, 2), (-0.3, 1, 1), (0.3, 1, 1)), 2, 1),
            ("island", ((0, 4, 3), (0, 2, 2), (0, 0.7, 0.5)), 3, 3.5)):
        fresh()
        points, faces = [], []
        for index, (x, xy, z) in enumerate(shells):
            box = add("cube", "Shell component", (x, 0, center), scale=(xy, xy, z))
            vertices, _faces = world(box)
            start = len(points)
            points.extend(vertices)
            faces.extend(tuple(start + vertex for vertex in polygon.vertices)[::(-1 if index % 2 else 1)]
                         for polygon in box.data.polygons)
            bpy.data.objects.remove(box, do_unlink=True)
        support = mesh_object("Unwelded components", points, faces)
        assert len(support.data.vertices) == 8 * len(shells)
        prop = add("cube", "Contained prop", (0, 0.1, center), scale=(0.1, 0.1, 0.1))
        assert abs(low_z(prop) - (center - 0.1)) < TOL
        check("closed_component_" + label, call(bpy.ops.angelo.set_down, objects=names(prop))
              and abs(low_z(prop) - rest) < TOL)


def point_touching_shells():
    """A box touching a tetrahedron's face at one point is a separate solid, whatever the vertex order (review r5:
    the shell first listed decided whether it read as a cavity). Every rotation of the box's vertex list must rest
    the prop at the same height, and never inside the box as a hollow."""
    tetra = [(0, 0, 0), (8, 0, 0), (0, 8, 0), (0, 0, 8), (2, 2, 4)]   # Its sloping face split at the touching point.
    tetra_faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 4), (2, 3, 4), (3, 1, 4)]
    corners = [(x, y, z) for z in (3, 4) for y in (1, 2) for x in (1, 2)]
    box_faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    rests = []
    for turn in range(len(corners)):
        fresh()
        order = corners[turn:] + corners[:turn]   # The same box, its vertices listed from another corner.
        moved = {corners.index(point): index for index, point in enumerate(order)}
        faces = tetra_faces + [tuple(len(tetra) + moved[vertex] for vertex in face) for face in box_faces]
        mesh_object("Box touching a tetrahedron", tetra + order, faces)
        prop = add("cube", "Prop in the box", (1.5, 1.5, 3.5), scale=(0.1, 0.1, 0.1))
        call(bpy.ops.angelo.set_down, objects=names(prop))
        rests.append(round(low_z(prop), 4))
    check("point_touching_shells_rest_the_same_for_every_vertex_order", len(set(rests)) == 1)
    check("point_touching_box_is_solid_not_a_cavity", rests[0] > 3.4)


def _fan(name, count, z, angle=0.0):
    points = [(0, 0, 0)]
    points.extend((math.cos(angle + i * math.tau / count), math.sin(angle + i * math.tau / count), 0)
                  for i in range(count))
    obj = mesh_object(name, points, [(0, i + 1, (i + 1) % count + 1) for i in range(count)])
    obj.location.z = z
    return obj


def dense_overlap():
    for triangles, angle in ((2048, 0.0), (10_000, 0.093)):
        fresh()
        stand = _fan("Dense support fan", triangles, 2)
        load = _fan("Dense load fan", triangles, 6, angle)
        select([load])
        tracemalloc.start()
        try:
            result, elapsed = run(bpy.ops.angelo.set_down)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        REPORT["timings"].append({"triangles_per_fan": triangles, "pair_upper_bound": triangles ** 2,
                                  "elapsed_s_with_tracing": elapsed, "peak_traced_bytes": peak})
        check("dense_radial_fan_%d" % triangles, result == {"FINISHED"} and abs(low_z(load) - low_z(stand)) < TOL
              and peak < 32 * 1024 ** 2)


def _grid(name, columns, rows, slope, height):
    points = [(x / columns, y / rows, slope[0] * (x / columns) + slope[1] * (y / rows))
              for y in range(rows + 1) for x in range(columns + 1)]
    faces = []
    stride = columns + 1
    for y in range(rows):
        for x in range(columns):
            a = y * stride + x
            faces.extend(((a, a + 1, a + stride + 1), (a, a + stride + 1, a + stride)))
    obj = mesh_object(name, points, faces)
    obj.location.z = height
    return obj


def dense_grids_and_ramps():
    cases = (
        ("aligned_flat_grids", (250, 200), (250, 200), (0, 0), (0, 0), 5, 1),
        ("cross_tessellated_parallel_ramps", (1000, 50), (50, 1000), (0.25, 0), (0.25, 0), 5, 1),
        ("intersecting_aligned_ramp", (200, 250), (200, 250), (0, 0), (0, 0.25), 1.0625, 1.25),
    )
    for label, mover_grid, support_grid, mover_slope, support_slope, start, rest in cases:
        fresh()
        support = _grid("Support grid", *support_grid, support_slope, 1)
        mover = _grid("Moving grid", *mover_grid, mover_slope, start)
        assert len(mover.data.polygons) == len(support.data.polygons) == 100_000
        narrow_phase = helpers_contact.triangle_spans
        batches = []

        def count(movers, supports):
            batches.append(len(movers))
            return narrow_phase(movers, supports)

        with patch.object(helpers_contact, "triangle_spans", count):
            result, elapsed = run(bpy.ops.angelo.set_down, objects=names(mover))
        REPORT["timings"].append({"case": label, "triangles_per_mesh": 100_000, "elapsed_s": elapsed,
                                  "narrow_pairs": sum(batches), "largest_batch": max(batches, default=0)})
        check(label, result == {"FINISHED"} and abs(mover.location.z - rest) < TOL and support.location.z == 1
              and 0 < max(batches, default=0) < helpers_contact.BATCH_PAIRS + 32 ** 2)


def unpruned_contact_work():
    count = 512
    amplitudes = (0.375, 0.625)
    footprints = []
    # Each triangle reaches both height extremes. Offset the fan rays so
    # their opposite extrema do not coincide and the raw drop bound is loose.
    for index, (height, radius, amplitude) in enumerate(zip((4, 0), (1.2, 1), amplitudes)):
        angles = (np.arange(count) + index / 3) * math.tau / count
        ring = np.column_stack((radius * np.cos(angles), radius * np.sin(angles),
                                height + amplitude * (-1.0) ** np.arange(count)))
        points = np.vstack(((0, 0, height), ring))
        faces = np.column_stack((np.zeros(count, dtype=int), np.arange(count) + 1,
                                 (np.arange(count) + 1) % count + 1))
        footprints.append(helpers_contact.Footprint(points, faces))
    mover, support = footprints
    assert not np.allclose(mover.slope, support.slope)
    assert (mover.low[:, 2] == mover.root.low[2]).all() and (support.high[:, 2] == support.root.high[2]).all()
    assert (mover.high[:, 2] == mover.root.high[2]).all() and (support.low[:, 2] == support.root.low[2]).all()
    pairs = []
    narrow = helpers_contact.Footprint._spans

    def record(footprint, target, left, right, shift):
        pairs.append(sum(map(len, left)))
        return narrow(footprint, target, left, right, shift)

    with patch.object(helpers_contact.Footprint, "_spans", record):
        start = time.perf_counter()
        drop = helpers_contact.first_contact(lambda band: mover.spans(support, limits=band), lambda _gap: False)
        elapsed = time.perf_counter() - start
        bounded_work = sum(pairs)
        bounded_batch = max(pairs, default=0)
        pairs.clear()
        reference = min(batch[:, 0].min() for batch in mover.spans(support) if len(batch))
    REPORT["timings"].append({"case": "height_bands_do_not_prune_two_fans", "elapsed_s": elapsed,
                              "triangles_per_fan": count, "narrow_pairs": bounded_work,
                              "unbounded_narrow_pairs": sum(pairs), "largest_batch": bounded_batch})
    check("different_slope_fans_reach_the_unbounded_scan_result",
          3 < drop == reference and bounded_work == sum(pairs) and 0 < bounded_batch <=
          helpers_contact.BATCH_PAIRS + 32 ** 2)

    # Feed disjoint contact spans in narrow-phase sized batches. The first
    # component crosses zero, and the band rescan must stop at the next gap.
    total = helpers_contact.LIFT_INTERVALS + helpers_contact.BATCH_PAIRS
    starts = -3.0 * np.arange(total) - 1
    spans = np.column_stack((starts, starts + 2))
    work = []

    def batches(limits):
        work.append(0)
        for chunk in np.array_split(spans, 4):
            start, end = limits()
            work[-1] += len(chunk)
            yield chunk[(chunk[:, 0] <= end) & (chunk[:, 1] >= start)]

    start = time.perf_counter()
    lift = helpers_contact.first_contact(batches, lambda _gap: False)
    REPORT["timings"].append({"case": "fragmented_lift", "elapsed_s": time.perf_counter() - start,
                              "intervals": total, "scan_counts": work, "interval_visits": sum(work)})
    check("fragmented_lift_rescans_and_stops_at_first_gap", lift == -1 and len(work) >= 3)


def unrepresentable_origin():
    for keys in (False, True):
        fresh()
        first = add("cube", "Otherwise eligible block", (3, 4, 7))
        detail = mesh_object("Distant detail", [(0, 0, 0), (1, 0, 0), (1, 1, 0)], [(0, 1, 2)])
        detail.location.x = 2 ** (18 if keys else 24)
        if keys:
            detail.shape_key_add(name="Basis")
            detail.shape_key_add(name="Narrow profile").data[1].co.x = 0.004
            detail.data.shape_keys.key_blocks["Narrow profile"].data[2].co.x = 0.004
        before = matrices(first, detail)
        points = [tuple(v.co) for v in detail.data.vertices]
        denied = refuses(bpy.ops.angelo.place_origin, "would lose mesh or shape-key detail", where="WORLD",
                          objects=names(first, detail))
        check("origin_precision_preserves_batch_" + ("shape_keys" if keys else "base_mesh"),
              denied and close(matrices(first, detail), before) and points == [tuple(v.co) for v in detail.data.vertices]
              and (not keys or abs(detail.data.shape_keys.key_blocks["Narrow profile"].data[1].co.x - 0.004) < 1e-6))

    fresh()
    fin = mesh_object("Tiny face on a large frame", [(0, 0, 0), (1024, 0, 0), (0, 1024, 0),
                      (0, 0, 1), (0.001, 0, 1), (0, 1, 1)], [(0, 1, 2), (3, 4, 5)])
    fin.location.x = 2 ** 18
    check("origin_rejects_a_local_collapse_inside_the_overall_extent_tolerance",
          refuses(bpy.ops.angelo.place_origin, "would lose mesh or shape-key detail", where="WORLD", objects=names(fin))
          and fin.location.x == 2 ** 18 and fin.data.polygons[1].area > 0)


def key_deformations():
    for axis, distance, relative in ((0, 2 ** 18, False), (1, -2 ** 19, True)):
        fresh()
        obj = mesh_object("Keyed panel", [(0, 0, 0), (1024, 0, 0), (0, 1024, 0)], [(0, 1, 2)])
        obj.location[axis] = distance
        basis = obj.shape_key_add(name="Basis")
        reference = obj.shape_key_add(name="Alternate profile") if relative else basis
        if relative:
            reference.points[0].co[axis] = 512
        detail = obj.shape_key_add(name="Small deformation")
        detail.relative_key = reference
        detail.points[0].co[axis] = reference.points[0].co[axis] + 0.001
        detail.value = 0.0   # New keys start at full influence (shape_key_add); the motion here is inactive.
        if relative:
            reference.value = 0.0
        assert detail.value == 0 and (not relative or reference.value == 0)
        old = detail.points[0].co[axis] - reference.points[0].co[axis]
        assert 0 < old < 0.002 and obj.data.polygons[0].area > 0
        check("origin_refuses_lost_motion_from_" + ("relative_key" if relative else "basis"),
              refuses(bpy.ops.angelo.place_origin, "would lose mesh or shape-key detail", where="WORLD",
                      objects=names(obj)) and obj.location[axis] == distance
              and detail.points[0].co[axis] - reference.points[0].co[axis] == old)
        # An exactly representable displacement at the same origin still succeeds.
        detail.points[0].co[axis] = reference.points[0].co[axis] + 0.25
        check("origin_keeps_representable_motion_" + str(axis),
              call(bpy.ops.angelo.place_origin, where="WORLD", objects=names(obj))
              and obj.location[axis] == 0 and detail.points[0].co[axis] - reference.points[0].co[axis] == 0.25)


def translated_key_rounding():
    # In-plane keys, then keys off the plane of a flat mesh (a thin axis: its only extent is the key's, review r5).
    for axis, offset, displacement in ((0, 10, 0.01), (1, -15.5, -0.013), (0, 42.25, 0.023),
                                       (2, 10, 0.01), (2, -37.75, 0.004), (2, 123.0, -0.02)):
        fresh()
        obj = mesh_object("Rounded key", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
        obj.location[axis] = offset
        basis = obj.shape_key_add(name="Basis")
        detail = obj.shape_key_add(name="Inactive detail")
        detail.points[0].co[axis] = displacement
        detail.value = 0.0
        old = detail.points[0].co[axis]
        assert detail.value == 0 and old != 0
        check("translated_key_rounding_axis%d_%g" % (axis, offset),
              call(bpy.ops.angelo.place_origin, where="WORLD", objects=names(obj))
              and obj.location[axis] == 0 and
              abs(detail.points[0].co[axis] - basis.points[0].co[axis] - old) < abs(offset) * 2 ** -23)


def absolute_key_interpolation():
    for axis, offset, span in ((0, 2 ** 18, 1024), (1, -2 ** 17, 640)):
        fresh()
        obj = mesh_object("Absolute keys", [(0, 0, 0), (span, 0, 0), (0, span, 0)], [(0, 1, 2)])
        obj.location[axis] = offset
        basis = obj.shape_key_add(name="Basis")
        keys = obj.data.shape_keys
        keys.use_relative = False
        keys.eval_time = 10
        first = obj.shape_key_add(name="First profile", from_mix=False)
        keys.eval_time = 25
        second = obj.shape_key_add(name="Second profile", from_mix=False)
        keys.eval_time = basis.frame
        first.points[0].co[axis] = span / 2
        second.points[0].co[axis] = span / 2 + 2 ** -10
        assert basis.frame < first.frame < second.frame and not keys.use_relative
        assert second.points[0].co[axis] > first.points[0].co[axis]
        check("absolute_sub_ulp_gap_refuses_%d" % axis, refuses(
            bpy.ops.angelo.place_origin, "would lose mesh or shape-key detail", where="WORLD", objects=names(obj))
            and obj.location[axis] == offset and second.points[0].co[axis] - first.points[0].co[axis] == 2 ** -10)
        # At 2^18, 1/8 of a 0.125 gap is a halfway tie that rounds to the first key.
        second.points[0].co[axis] = span / 2 + 0.25
        check("absolute_representable_gap_survives_%d" % axis,
              call(bpy.ops.angelo.place_origin, where="WORLD", objects=names(obj))
              and obj.location[axis] == 0 and second.points[0].co[axis] - first.points[0].co[axis] == 0.25)


def edit_origin_undo():
    fresh()
    parent = add("cube", "Edited chamfer", (0, 5, 2))
    bevel = parent.modifiers.new("Object-mode chamfer", "BEVEL")
    bevel.width, bevel.show_in_editmode = 0.17, False
    child = add("cone", "Pendant", (1, -0.25, 2))
    child.parent = parent
    select([parent])
    bpy.context.preferences.edit.use_global_undo = True
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    bpy.ops.mesh.select_all(action="DESELECT")
    bm = bmesh.from_edit_mesh(parent.data)
    for vertex in bm.verts:
        vertex.select_set(vertex.co.z > 0 and vertex.co.x > 0)
    bmesh.update_edit_mesh(parent.data)
    before = matrices(parent, child)
    geometry, parent_inverse = world(parent)[0], child.matrix_parent_inverse.copy()
    local = [tuple(v.co) for v in bm.verts]
    assert bpy.ops.ed.undo_push(message="Edit Mode origin baseline") == {"FINISHED"}
    done = bpy.ops.angelo.place_origin("EXEC_DEFAULT", True, where="SELECTION")
    after = matrices(parent, child)
    check("origin_verifies_the_same_edit_mode_geometry_with_a_hidden_bevel",
          done == {"FINISHED"} and bpy.context.mode == "EDIT_MESH" and close(after[0].translation, (1, 5, 3))
          and close(after[1], before[1]) and close(world(parent)[0], geometry)
          and not close(child.matrix_parent_inverse, parent_inverse))
    assert bpy.ops.ed.undo() == {"FINISHED"}
    scene = bpy.context.scene
    parent, child = scene.objects["Edited chamfer"], scene.objects["Pendant"]
    restored = bmesh.from_edit_mesh(parent.data)
    check("one_edit_mode_undo_restores_origin_mesh_and_child_parent_inverse",
          bpy.context.mode == "EDIT_MESH" and close(matrices(parent, child), before)
          and local == [tuple(v.co) for v in restored.verts] and close(child.matrix_parent_inverse, parent_inverse))
    bpy.ops.object.mode_set(mode="OBJECT")


def align_assemblies():
    fresh()
    root = add("cube", "Bracket root", (0, 0, 0))
    arm = add("cube", "Overhanging arm", (-4, 0, 0))
    arm.parent = root
    lamp = bpy.data.objects.new("Rig light", bpy.data.lights.new("Rig light", "POINT"))
    bpy.context.scene.collection.objects.link(lamp)
    lamp.parent, lamp.location.x = root, -30
    marker = empty("Framing marker", (-40, 0, 0))
    marker.parent = root
    check("line_up_measures_the_whole_root", call(bpy.ops.angelo.line_up, target="WORLD", anchor="MIN",
          axis_y=False, axis_z=False, objects=names(root, arm)) and abs(root.location.x - 5) < TOL
          and abs(min(p.x for p in world(arm)[0])) < TOL)

    held = bpy.data.collections.new("Instanced shelf geometry")
    move_to(add("cube", "Shelf", (0, 0, 1), scale=(1, 1, 0.5)), held)
    active = empty("Fixed shelf assembly", (4, 0, 0))
    attached = empty("Shelf instancer", (0, 0, 2), instance=held)
    attached.parent = active
    ornament = add("ico_sphere", "Shelf ornament", (4, 0, 8), radius=0.25)
    check("line_up_measures_instances_on_the_fixed_target", call(bpy.ops.angelo.line_up, objects=names(ornament),
          active=active.name, axis_x=False, axis_y=False, anchor="MIN", anchor_to="MAX")
          and abs(low_z(ornament) - 3.5) < TOL and active.location.x == 4)

    fresh()
    ends = [add("cube", "Fixed cart", (x, 0, 0)) for x in (0, 12)]
    middle = add("cube", "Long cart", (3, 0, 0))
    handle = add("cube", "Cart handle", (4, 0, 0))
    handle.parent = middle
    camera = bpy.data.objects.new("Cart camera", bpy.data.cameras.new("Cart camera"))
    bpy.context.scene.collection.objects.link(camera)
    camera.parent, camera.location.x = middle, 40
    fixed = matrices(*ends)
    check("distribute_measures_assembly_gaps_and_keeps_the_ends", call(bpy.ops.angelo.distribute,
          anchor="GAPS", objects=names(ends[1], handle, middle, ends[0])) and close(matrices(*ends), fixed)
          and abs(middle.location.x - 4) < TOL and abs(handle.matrix_world.translation.x - 8) < TOL)


def mirror_copy_snapshot():
    scene = fresh()
    parent = add("cube", "Frame", (3, 0, 0))
    child = add("cone", "Child part", (0.5, 0, 0))
    child.parent = parent
    source = add("cube", "Independent keyed part", (-2, 1, 3))
    source.shape_key_add(name="Basis")
    source.shape_key_add(name="Wide").data[0].co.x -= 0.5
    meshes, objects = set(bpy.data.meshes), set(scene.objects)
    for selection in (names(source, parent), names(parent, child)):
        check("mirror_parent_refused_before_copying_" + selection, refuses(bpy.ops.angelo.mirror_across,
              "or use Live Mirror", objects=selection, method="COPY", centre="WORLD")
              and meshes == set(bpy.data.meshes) and objects == set(scene.objects))

    select([source])
    declaration = next(item for item in helpers_ops.WRAPPED_OPS if item["kind"] == "mirror_across")
    context = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, owned_ids=())
    before = wrapped_op_snapshots.take(context, source, {}, extra=declaration["facts"])
    assert call(bpy.ops.angelo.mirror_across, objects=names(source), method="COPY", centre="WORLD")
    after = wrapped_op_snapshots.take(context, source, {}, before=before, extra=declaration["facts"])
    params = {"method": "COPY", "centre": "WORLD", "axis": "X", "objects": [source.name]}
    check("wrapped_copy_check_reads_real_runner_snapshot_and_new_mesh",
          all(item["passed"] for item in declaration["checks"](params, before, after))
          and declaration["new_ids"] == {"MESH"} and len(set(bpy.data.meshes) - meshes) == 1)
    reflected = scene.objects[after["created"][0]["name"]]
    reflected.data.shape_keys.key_blocks["Wide"].data[0].co.y += 0.33
    damaged = wrapped_op_snapshots.take(context, source, {}, before=before, extra=declaration["facts"])
    check("wrapped_copy_rejects_a_corrupted_key_in_real_snapshot",
          not all(item["passed"] for item in declaration["checks"](params, before, damaged)))


def mirror_selected_snapshot():
    scene = fresh()
    first = add("cube", "Bracket", (2, -1, 3))
    second = add("cone", "Negative-scale pin", (-3, 2, 1), scale=(-1, 1.5, 0.5))
    decoy = add("cube", "Unselected block", (-1, -3, 1))
    select([first, second], first)
    declaration = next(item for item in helpers_ops.WRAPPED_OPS if item["kind"] == "mirror_across")
    context = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, owned_ids=())
    facts = declaration["facts"]
    before = wrapped_op_snapshots.take(context, first, {}, extra=facts)
    assert set(before["mirror_selection"]) == {first.name, second.name} and decoy.name in before["objects"]
    assert call(bpy.ops.angelo.mirror_across, objects="[]", method="COPY", centre="WORLD")
    after = wrapped_op_snapshots.take(context, first, {}, before=before, extra=facts)
    params = {"method": "COPY", "centre": "WORLD", "axis": "X", "objects": []}
    checks = declaration["checks"](params, before, after)
    check("wrapped_copy_uses_both_selected_sources_including_negative_scale",
          len(checks) == 2 and all(item["passed"] for item in checks))

    copies = [scene.objects[row["name"]] for row in after["created"]]
    assert len(copies) == 2
    for copy in copies:
        copy.data.flip_normals()
        damaged = wrapped_op_snapshots.take(context, first, {}, before=before, extra=facts)
        check("wrapped_copy_rejects_reversed_winding_" + copy.name,
              len(damaged["created"]) == 2 and sum(item["passed"] for item in
                                                  declaration["checks"](params, before, damaged)) == 1)
        copy.data.flip_normals()


def locks_and_solidify():
    fresh()
    root = add("cube", "Locked prop", (3, 0, 4))
    root.lock_location[2] = True
    before = matrices(root)
    for operator, options in ((bpy.ops.angelo.set_down, {"support": "FLOOR"}),
                              (bpy.ops.angelo.place_origin, {"where": "WORLD"}),
                              (bpy.ops.angelo.line_up, {"target": "WORLD", "anchor": "ORIGIN"})):
        check("locked_translation_" + operator.idname(), refuses(operator, "transform locks", objects=names(root),
              **options) and close(matrices(root), before))
    root.lock_location = (True, False, False)
    check("set_down_can_keep_an_unrelated_lock", call(bpy.ops.angelo.set_down, support="FLOOR", objects=names(root))
          and abs(low_z(root)) < TOL and root.location.x == 3)

    fresh()
    parent = empty("Rotated parent")
    parent.rotation_euler.z = math.pi / 2
    middle = add("cube", "Locked spacing prop", (0, -4, 0))
    middle.parent = parent
    middle.lock_location[1] = True
    a, b = [add("cube", "Fixed", (x, 0, 0)) for x in (0, 12)]
    before = matrices(a, middle, b)
    check("distribute_checks_locked_channels_in_parent_space", refuses(bpy.ops.angelo.distribute, "transform locks",
          objects=names(a, middle, b)) and close(matrices(a, middle, b), before))
    middle.lock_location[1] = False
    middle.lock_rotation[0] = True
    a.rotation_euler.x = 0.3
    before = matrices(a, middle)
    check("line_up_rotation_matching_cannot_overwrite_a_locked_basis", refuses(bpy.ops.angelo.line_up,
          "transform locks", objects=names(a, middle), active=a.name, rotation=True,
          axis_x=False, axis_y=False, axis_z=False) and close(matrices(a, middle), before))

    fresh()
    flat = add("plane", "Collapsed extrusion", scale=(1, 1, 0))
    plate = add("plane", "Finite thickness", (5, 0, 0), scale=(0.5, 2, 1))
    select([plate, flat], plate)
    check("solidify_refuses_collapsed_thickness_before_the_batch", refuses(bpy.ops.angelo.add_modifier,
          "Solidify needs nonzero thickness", kind="SOLIDIFY") and not flat.modifiers and not plate.modifiers)


def main():
    try:
        for phase in (side_contact_and_winding, closed_component_nesting, point_touching_shells, dense_overlap,
                      dense_grids_and_ramps,
                      unpruned_contact_work,
                      unrepresentable_origin, translated_key_rounding, absolute_key_interpolation,
                      key_deformations, edit_origin_undo, align_assemblies, mirror_copy_snapshot,
                      mirror_selected_snapshot, locks_and_solidify):
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["success"] = all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-r2-scene.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
