# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers r1 regressions through Blender operators and independent world-space checks."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import traceback

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from angelo_agent import helpers_system
from test_blender_helpers import OUT, TOL, add, fresh, low_z, nearest_error, select, signed_volume, world

REPORT = {"phase": "start", "success": False, "checks": {}}


def check(name, passed):
    REPORT["checks"][name] = bool(passed)


def call(operator, **props):
    return operator("EXEC_DEFAULT", **props) == {"FINISHED"}


def refuses(operator, expected, **props):
    try:
        operator("EXEC_DEFAULT", **props)
    except RuntimeError as error:
        return expected in str(error)
    return False


def names(*objects):
    return json.dumps([obj if isinstance(obj, str) else obj.name for obj in objects])


def close(actual, expected):
    return np.shape(actual) == np.shape(expected) and np.allclose(actual, expected, atol=TOL, rtol=0)


def matrices(*objects):
    bpy.context.view_layer.update()
    return [obj.matrix_world.copy() for obj in objects]


def empty(name, location=(0, 0, 0), collection=None, instance=None):
    obj = bpy.data.objects.new(name, None)
    (collection or bpy.context.scene.collection).objects.link(obj)
    obj.location = location
    if instance is not None:
        obj.instance_type = "COLLECTION"
        obj.instance_collection = instance
    return obj


def mesh_object(name, points=(), faces=()):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def edge_contacts():
    fresh()
    # The intersecting strip is x [-0.4, 0.4], y [-0.25, 0.25]. Its highest point
    # is an edge crossing. The bent leg of the support is outside the moving footprint.
    xy = [(-0.4, -3), (0.4, -3), (0.4, 1.2), (2.3, 1.2), (2.3, 3), (-0.4, 3)]
    support = mesh_object("Bent ramp", [(x, y, 1.4 + 0.3 * x + 0.18 * y) for x, y in xy], [tuple(range(6))])
    mover = mesh_object("Crossing panel", [(-3, -0.25, 0), (3, -0.25, 0), (3, 0.25, 0), (-3, 0.25, 0)],
                        [(0, 1, 2, 3)])
    for obj in (mover, support):
        obj.scale = (0.8, 1.7, 1.0)
        obj.rotation_euler.z = 0.67
        obj.location = (-2.1, 1.8, 0)
    mover.location.z = 5.2
    select([mover])
    expected = 1.4 + 0.3 * 0.4 + 0.18 * 0.25
    check("edge_crossing_on_a_rotated_concave_ramp", call(bpy.ops.angelo.set_down) and abs(low_z(mover) - expected) < TOL)

    fresh()
    deck = add("cube", "Negative scale enclosure", (0.2, -0.7, 1.8), (0, 0, 0.39), scale=(2.1, 1.8, -0.7))
    prop = add("ico_sphere", "Entirely enclosed", (0.3, -0.6, 1.65), (0.3, 0.5, 0.1), radius=0.18)
    select([prop])
    expected = max(point.z for point in world(deck)[0])
    check("negative_determinant_support_lifts_contained_prop",
          call(bpy.ops.angelo.set_down) and abs(low_z(prop) - expected) < TOL)


def move_to(obj, collection):
    for owner in obj.users_collection:
        owner.objects.unlink(obj)
    collection.objects.link(obj)


def instance_points(owner):
    points = []
    for entry in bpy.context.evaluated_depsgraph_get().object_instances:
        if entry.is_instance and entry.parent.original == owner and entry.object.type == "MESH":
            points.extend(tuple(entry.matrix_world @ vertex.co) for vertex in entry.object.data.vertices)
    return np.asarray(points)


def assemblies_and_empty_geometry():
    fresh()
    root = empty("Assembly", (0, 0, 7))
    root.rotation_euler.z = 0.46
    root.scale = (1.2, 0.8, 1.0)
    child = add("cone", "Attached shell", (0.1, 0, -0.1), (0.3, 0.1, 0.2), scale=(0.25, 0.3, 0.4))
    child.parent = root
    nested = bpy.data.collections.new("Nested components")
    inner = bpy.data.collections.new("Internal components")
    move_to(add("ico_sphere", "Hanging weight", (0, 0, -0.4), radius=0.36), inner)
    empty("Nested instance", (0.2, 0, -1.3), collection=nested, instance=inner)
    emitter = empty("Attached instancer", (0, 0, -0.5), instance=nested)
    emitter.parent = root

    source = bpy.data.collections.new("Unlinked platform source")
    move_to(add("cube", "Platform mesh", scale=(2.0, 2.2, 0.25)), source)
    platform = empty("Visible platform", (0, 0, 1.35), instance=source)
    platform.rotation_euler.z = -0.33
    before = instance_points(emitter)
    top = instance_points(platform)[:, 2].max()
    shell = np.asarray(world(child)[0])
    shift = top - before[:, 2].min()
    check("fixture_instance_is_lower_than_the_attached_real_mesh", before[:, 2].min() < shell[:, 2].min())
    select([root, child], root)
    done = call(bpy.ops.angelo.set_down)
    check("assembly_rests_on_collection_instance", done and close(instance_points(emitter), before + (0, 0, shift))
          and close(world(child)[0], shell + (0, 0, shift)) and abs(root.location.z - (7 + shift)) < TOL)

    fresh()
    host = add("ico_sphere", "Instance-only geometry", (1, 0.4, 4), (0, 0, 0.4), scale=(1.1, 0.65, 0.85))
    host.data.transform(Matrix.Translation((0.2, -0.3, -0.8)))
    group = bpy.data.node_groups.new("Instanced input", "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    incoming = group.nodes.new("NodeGroupInput")
    outgoing = group.nodes.new("NodeGroupOutput")
    instancer = group.nodes.new("GeometryNodeGeometryToInstance")
    group.links.new(incoming.outputs["Geometry"], instancer.inputs["Geometry"])
    group.links.new(instancer.outputs["Instances"], outgoing.inputs["Geometry"])
    host.modifiers.new("Instance-only output", "NODES").node_group = group
    select([host])
    before = instance_points(host)
    done = call(bpy.ops.angelo.set_down, support="FLOOR")
    check("geometry_nodes_instances_count_without_an_evaluated_host_mesh",
          done and len(before) and close(instance_points(host), before - (0, 0, before[:, 2].min())))

    fresh()
    blank = mesh_object("Empty mesh below")
    masked = add("cube", "Empty evaluated support", (0, 0, 0.5))
    masked.modifiers.new("No weights", "MASK")
    foot = add("cylinder", "Cylinder", (0, 0, 4), scale=(0.7, 0.7, 0.3))
    cap = add("cube", "Cap", (0.07, 0, 6), scale=(0.21, 0.23, 0.2))
    receipt = helpers_system.set_down(bpy.context, [foot, cap])
    check("empty_supports_are_reported_before_a_valid_stack",
          {blank.name, masked.name} <= set(receipt["skipped_supports"])
          and abs(low_z(foot)) < TOL and abs(low_z(cap) - max(p.z for p in world(foot)[0])) < TOL)

    fresh()
    valid = add("cube", "Would have moved", (0, 0, 3))
    no_geometry = add("cone", "Evaluated empty mover", (0, 0, 7))
    no_geometry.modifiers.new("No weights", "MASK")
    before = matrices(valid, no_geometry)
    points = world(valid)[0]
    denied = refuses(bpy.ops.angelo.set_down, "Evaluated empty mover has no evaluated geometry in its assembly",
                      objects=names(valid, no_geometry), support="FLOOR", origin_to_bottom=True)
    check("empty_mover_blocks_the_whole_combined_origin_and_drop",
          denied and close(matrices(valid, no_geometry), before) and close(world(valid)[0], points))

    fresh()
    prop = add("cube", "Moving prop", (0, 0, 5), scale=(0.2, 0.2, 0.2))
    deck = add("cube", "Following deck", (0, 0, -4), scale=(1.1, 0.9, 0.2))
    follows = deck.constraints.new("COPY_LOCATION")
    follows.target = prop
    follows.use_x = follows.use_y = False
    follows.use_offset = True
    before = matrices(prop, deck)
    denied = refuses(bpy.ops.angelo.set_down, "support Following deck changed during placement", objects=names(prop))
    check("support_following_a_mover_restores_the_batch", denied and close(matrices(prop, deck), before))


def origin_dependencies():
    fresh()
    allowed = add("cylinder", "First origin", (8, 3, 2), (0.2, 0.4, 0))
    linked_a = add("ico_sphere", "Shared origin A", (-3, 1, 2), scale=(0.4, 0.6, 0.5))
    linked_b = linked_a.copy()
    linked_b.name = "Shared origin B"
    bpy.context.scene.collection.objects.link(linked_b)
    linked_b.location = (1, 4, 2)
    batch = [allowed, linked_a, linked_b]
    before = matrices(*batch)
    points = [world(obj)[0] for obj in batch]
    denied = refuses(bpy.ops.angelo.place_origin, "Shared origin A shares its mesh", where="WORLD", objects=names(*batch))
    check("selected_mesh_users_cannot_change_an_earlier_origin",
          denied and close(matrices(*batch), before) and all(close(world(obj)[0], saved) for obj, saved in zip(batch, points)))
    denied = refuses(bpy.ops.angelo.place_origin, "Shared origin A shares its mesh",
                      where="WORLD", objects=names(linked_a))
    check("unchosen_mesh_user_also_blocks_origin_placement", denied and close(matrices(*batch), before))

    for kind, label in (("MIRROR", "Local mirror"), ("ARRAY", "World driven array")):
        origin = add("cone", "Origin sensitive " + kind, (2, -3, 3), (0.3, 0.5, 0.7), scale=(0.45, 0.9, 0.6))
        modifier = origin.modifiers.new(label, kind)
        if kind == "ARRAY":
            modifier.use_object_offset = True
            modifier.offset_object = empty("Array frame", (0, 7, -3))
        before = matrices(allowed, origin)
        initial = world(origin)[0]
        denied = refuses(bpy.ops.angelo.place_origin, f"The {label} modifier on {origin.name}", where="WORLD",
                          objects=names(allowed, origin))
        check("origin_refuses_" + kind.lower(), denied and close(matrices(allowed, origin), before)
              and close(world(origin)[0], initial))

    target = add("cube", "Constraint target", (3, 2, 4), (0.2, 0.5, 0.1), scale=(0.8, 1.3, 0.9))
    follower = add("cone", "Constrained child", (1, 0, 0))
    follower.parent = target
    constraint = follower.constraints.new("COPY_LOCATION")
    constraint.target = target
    before = matrices(allowed, target, follower)
    denied = refuses(bpy.ops.angelo.place_origin, "Constrained child depends on the origin or transform of Constraint target",
                      where="WORLD", objects=names(allowed, target))
    check("origin_refuses_dependency_on_parent_origin", denied and close(matrices(allowed, target, follower), before))

    constraint.target = None
    follower.constraints.remove(constraint)
    outside_child = empty("Independent constraint owner", (-4, 8, 3))
    constraint = outside_child.constraints.new("DAMPED_TRACK")
    constraint.target = target
    before = matrices(target, outside_child)
    denied = refuses(bpy.ops.angelo.place_origin, "Independent constraint owner depends on", where="CURSOR",
                      objects=names(target))
    check("origin_refuses_non_child_dependency", denied and close(matrices(target, outside_child), before))


def ordinary_origin_batch():
    fresh()
    parent = add("cube", "Keyed parent", (2, -4, 7), (0.13, 0.37, 0.45), scale=(-0.9, 1.8, 0.7))
    child = add("cylinder", "Selected child", (1, 2, 0), (0.4, 0.08, 0.32), scale=(0.4, 0.6, 0.7))
    child.parent = parent
    grandchild = empty("Unselected leaf", (0.7, 1.2, 1.6))
    grandchild.parent = child
    parent.shape_key_add(name="Basis")
    key = parent.shape_key_add(name="Raised corner")
    key.points[0].co.z += 0.23
    key.value = 0.65
    leaf = matrices(grandchild)[0]
    points = [world(obj)[0] for obj in (parent, child)]
    key_points = [parent.matrix_world @ point.co for point in key.points]
    select([grandchild])  # Named Place Origin follows the guide even when another object is selected.
    applied = call(bpy.ops.angelo.place_origin, where="WORLD", objects=names(child, parent))
    check("nested_origins_preserve_evaluated_and_keyed_geometry", applied
          and all(matrix.translation.length < TOL for matrix in matrices(parent, child))
          and close(world(parent)[0], points[0]) and close(world(child)[0], points[1])
          and close([parent.matrix_world @ point.co for point in key.points], key_points)
          and close(grandchild.matrix_world, leaf))

    fresh()
    tall = add("cone", "Tilted prop", (2, 1, 3), (0.2, -0.4, 0.5), scale=(0.4, 0.7, 1.1))
    select([tall])
    check("combined_origin_to_bottom_and_drop", call(bpy.ops.angelo.set_down, origin_to_bottom=True)
          and abs(tall.matrix_world.translation.z) < TOL and abs(low_z(tall)) < TOL)


def batch_refusals():
    fresh()
    first = add("cube", "Selected points", (0, 2, 4))
    last = add("cone", "No selected points", (4, -2, 6))
    select([first, last], first)
    bpy.ops.object.mode_set(mode="EDIT")
    chosen = {}
    for obj in (first, last):
        bm = bmesh.from_edit_mesh(obj.data)
        for vertex in bm.verts:
            vertex.select_set(obj == first and vertex.co.z > 0)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(obj.data)
        chosen[obj] = [vertex.select for vertex in bm.verts]
    before = matrices(first, last)
    first_points = world(first)[0]
    denied = refuses(bpy.ops.angelo.place_origin, "No selected points needs selected points in Edit Mode",
                      where="SELECTION", objects=names(first, last))
    check("per_object_edit_selection_preflight", denied and bpy.context.mode == "EDIT_MESH"
          and close(matrices(first, last), before) and close(world(first)[0], first_points)
          and all([v.select for v in bmesh.from_edit_mesh(obj.data).verts] == flags for obj, flags in chosen.items()))
    bpy.ops.object.mode_set(mode="OBJECT")

    fresh()
    mesh = add("cone", "Mirrorable", (3, 1, 2))
    camera = bpy.data.objects.new("Camera selection", bpy.data.cameras.new("Helper camera"))
    bpy.context.scene.collection.objects.link(camera)
    before = set(bpy.data.objects)
    denied = refuses(bpy.ops.angelo.mirror_across, "Check Camera selection", method="LIVE", centre="WORLD",
                      objects=names(mesh, camera))
    check("invalid_mirror_batch_creates_neither_center_nor_modifier", denied and set(bpy.data.objects) == before
          and not len(mesh.modifiers))

    template = add("ico_sphere", "Library prop", (5, 1, 2), radius=0.6)
    path = OUT / "helpers-review-library.blend"
    bpy.data.libraries.write(str(path), {template})
    bpy.data.objects.remove(template, do_unlink=True)
    with bpy.data.libraries.load(str(path), link=True) as (_links, target):
        target.objects = ["Library prop"]
    linked = target.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    before = matrices(mesh, linked)
    denied = refuses(bpy.ops.angelo.line_up, "Library prop is linked or read-only", target="WORLD", anchor="ORIGIN",
                      objects=names(mesh, linked))
    check("linked_rna_transforms_block_the_whole_batch", denied and close(matrices(mesh, linked), before))

    override = linked.override_create(remap_local_usages=True)
    select([mesh, override], mesh)
    denied = refuses(bpy.ops.angelo.add_modifier, f"{override.name} is a library override", kind="BEVEL")
    check("override_modifiers_refused_before_first_add", denied and not len(mesh.modifiers) and not len(override.modifiers))


def alignment_and_distribution():
    fresh()
    ancestor = empty("Head", (2, 2, 1))
    ancestor.rotation_euler.z = 0.48
    ancestor.scale = (0.9, 1.6, 1.0)
    intermediary = empty("Intermediary", (0.8, -1.2, 0))
    intermediary.parent = ancestor
    target = empty("Fixed grandchild", (-2, 1.4, 0.3))
    target.parent = intermediary
    tip = add("cone", "Eligible child of the target", (1, -0.9, 0), (0.2, 0.3, 0.1))
    tip.parent = target
    mover = add("cube", "Independent assembly", (-4, 3, 1), (0, 0, 0.6), scale=(0.4, 0.7, 0.5))
    carried = empty("Carried once", (0.5, 0.7, 2))
    carried.parent = mover
    before = matrices(ancestor, intermediary, target, mover, carried)
    applied = call(bpy.ops.angelo.line_up, objects=names(ancestor, target, carried, tip, intermediary, mover),
                   active=target.name, axis_x=False, axis_y=True, axis_z=False, anchor="ORIGIN")
    after = matrices(ancestor, intermediary, target, mover, carried)
    move = after[3].translation - before[3].translation
    check("line_up_leaves_target_and_its_ancestors_fixed", applied and close(after[:3], before[:3])
          and abs(tip.matrix_world.translation.y - before[2].translation.y) < TOL
          and abs(after[3].translation.y - before[2].translation.y) < TOL
          and close(after[4].translation, before[4].translation + move))
    denied = refuses(bpy.ops.angelo.line_up, "without carrying the active target", objects=names(ancestor, target),
                      active=target.name)
    check("only_ancestors_is_a_refusal", denied and close(matrices(ancestor, intermediary, target), before[:3]))

    fresh()
    row = [add("cube", f"Packed {i}", (0, y, 0), rotation=(0, 0, 0.1 * i), scale=(0.2, size, 0.6))
           for i, (y, size) in enumerate(((-1.0, 3.5), (-0.1, 0.15), (0.15, 0.26), (0.9, 4.2)))]
    receipt = helpers_system.distribute(bpy.context, [row[i] for i in (2, 0, 3, 1)], axis="Y")
    check("overfilled_span_reports_even_centers_and_preserves_order",
          receipt["requested_anchor"] == "GAPS" and receipt["anchor"] == "CENTER"
          and close([obj.matrix_world.translation.y for obj in row], np.linspace(-1.0, 0.9, 4)))


def mirror_geometry():
    fresh()
    parent = empty("Nonuniform parent", (0.7, -1.2, 0.3))
    parent.scale = (2.1, 0.72, 1.5)
    pivot = empty("Sheared pivot", (0.2, -0.15, 0.35))
    pivot.parent = parent
    pivot.rotation_euler = (0.47, -0.21, 0.64)
    part = add("ico_sphere", "Asymmetric keyed part", (5, 2, -1), (0.3, 0.63, -0.41), scale=(-0.8, 0.6, 1.2))
    part.parent = parent
    part.shape_key_add(name="Basis")
    key = part.shape_key_add(name="Peak")
    key.points[3].co += Vector((0.3, -0.4, 0.65))
    key.value = 0.8
    frame = matrices(pivot)[0]
    reflect = frame @ Matrix.Diagonal((1, -1, 1, 1)) @ frame.inverted()
    original = world(part)[0]
    reflected = [reflect @ point for point in original]
    props = {"centre": "ACTIVE", "axis": "Y", "objects": names(part), "active": pivot.name}
    made = call(bpy.ops.angelo.mirror_across, method="COPY", **props)
    copy = bpy.data.objects["Asymmetric keyed part Mirrored"]
    check("negative_scaled_copy_preserves_sheared_reflection_and_winding", made
          and copy.matrix_world.determinant() > 0 and signed_volume(copy) > 0
          and close(world(copy)[0], reflected) and close(world(part)[0], original))
    copied_key = copy.data.shape_keys.key_blocks["Peak"]
    key.value = copied_key.value = 0.31
    original = world(part)[0]
    reflected = [reflect @ point for point in original]
    check("copy_keeps_independently_editable_reflected_shape_keys", close(world(copy)[0], reflected))
    live = call(bpy.ops.angelo.mirror_across, method="LIVE", **props)
    points = world(part)[0]
    expected = original + reflected
    check("live_and_copy_use_same_sheared_plane", live and max(nearest_error(expected, points),
          nearest_error(points, expected)) < TOL)

    first = add("cylinder", "Copy eligible", (1, -3, 4), (0.4, 0.5, 0.6))
    for kind in ("ARRAY", "SCREW"):
        obj = add("cone", f"Directional {kind}", (3, 1, -4))
        modifier = obj.modifiers.new(f"Directional {kind}", kind)
        if kind == "ARRAY":
            modifier.constant_offset_displace = (0, 2, -1)
            modifier.use_constant_offset = True
        before = set(bpy.data.objects), set(bpy.data.meshes)
        denied = refuses(bpy.ops.angelo.mirror_across, f"Apply or remove the {modifier.name} modifier on {obj.name}",
                          centre="WORLD", method="COPY", objects=names(first, obj))
        check("copy_refuses_direction_dependent_" + kind.lower(),
              denied and set(bpy.data.objects) == before[0] and set(bpy.data.meshes) == before[1])


def agent_json_and_undo():
    current = fresh()
    local = add("ico_sphere", "Brass pin", (-4, 2, 5), radius=0.35)
    other = bpy.data.scenes.new("Different scene")
    remote = bpy.data.objects.new("Remote frame", None)
    other.collection.objects.link(remote)
    select([local])
    before = matrices(local)[0]
    cases = ("null", "{}", '"Brass pin"', "[null]", '["Brass pin", 3]')
    check("nonlist_json_never_falls_back_to_selection", all(
        refuses(bpy.ops.angelo.set_down, "Objects must be a JSON array of object names", objects=value)
        for value in cases) and close(matrices(local)[0], before))
    for missing in ("Unknown prop", remote.name):
        denied = refuses(bpy.ops.angelo.set_down, f"No object named {missing} in the current scene",
                          objects=names(local, missing))
        check("agent_named_refusal_" + missing, denied and close(matrices(local)[0], before))
    denied = refuses(bpy.ops.angelo.line_up, "No object named Remote frame in the current scene",
                      objects=names(local), active=remote.name)
    check("foreign_active_refused", denied and bpy.context.scene == current and close(matrices(local)[0], before))

    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.ed.undo_push(message="Quick Helpers test setup")
    done = bpy.ops.angelo.set_down("EXEC_DEFAULT", True, support="FLOOR", objects=names(local, local, local))
    check("repeated_names_apply_one_drop", done == {"FINISHED"} and abs(low_z(local)) < TOL)
    undone = bpy.ops.ed.undo() == {"FINISHED"}
    local = bpy.context.scene.objects["Brass pin"]
    check("one_undo_restores_the_named_move", undone and close(matrices(local)[0], before))
    select([local])
    check("explicit_empty_array_uses_selection", call(bpy.ops.angelo.set_down, support="FLOOR", objects="[]")
          and abs(low_z(local)) < TOL)
    tall = add("cylinder", "Second named prop", (5, -5, 9), (0.12, 0, 0.24))
    local.location.z = 6
    bpy.ops.object.select_all(action="DESELECT")
    check("explicit_names_work_without_a_selection", call(bpy.ops.angelo.set_down, objects=names(tall, local))
          and abs(low_z(tall)) < TOL and abs(low_z(local)) < TOL)


def modifiers_in_world_units():
    fresh()
    small = add("cube", "Small unapplied", scale=(0.1, 0.1, 0.1))
    large = add("cube", "Large unapplied", (5, 0, 0), scale=(3, 3, 3))
    applied = add("cube", "Large applied", (-5, 0, 0), size=6)
    cubes = (small, large, applied)
    select(cubes)
    extents = [np.asarray(world(obj)[0]).max(axis=0) for obj in cubes]
    done = call(bpy.ops.angelo.add_modifier, kind="BEVEL")
    offsets = [high[0] - max(p.x for p in world(obj)[0] if abs(p.y - high[1]) < TOL)
               for obj, high in zip(cubes, extents)]
    check("evaluated_bevel_width_scales_in_world", done and close(offsets, (0.002, 0.06, 0.06)))
    check("smooth_by_angle_on_each_mesh", call(bpy.ops.angelo.add_modifier, kind="SMOOTH_BY_ANGLE")
          and all(any(mod.type == "NODES" for mod in obj.modifiers) for obj in cubes))
    bpy.ops.object.mode_set(mode="EDIT")
    check("smooth_by_angle_exec_checks_the_blender_poll", not bpy.ops.object.shade_auto_smooth.poll()
          and refuses(bpy.ops.angelo.add_modifier, "Smooth by Angle is unavailable", kind="SMOOTH_BY_ANGLE"))
    bpy.ops.object.mode_set(mode="OBJECT")

    fresh()
    scaled = add("plane", "Unapplied plate", scale=(0.6, 2.4, 1.25))
    baked = add("plane", "Applied plate", (5, 0, 0), size=4.8)
    select([scaled, baked])
    done = call(bpy.ops.angelo.add_modifier, kind="SOLIDIFY")
    thicknesses = [np.ptp(np.asarray(world(obj)[0])[:, 2]) for obj in (scaled, baked)]
    check("evaluated_solidify_thickness_on_unapplied_and_applied_frames", done and close(thicknesses, (0.05, 0.096)))

    invalid = mesh_object("Empty evaluated sizing input")
    select([baked, invalid], baked)
    count = len(baked.modifiers)
    denied = refuses(bpy.ops.angelo.add_modifier, "Empty evaluated sizing input has no evaluated geometry to measure",
                      kind="BEVEL")
    check("modifier_sizes_preflight_the_entire_batch", denied and len(baked.modifiers) == count and not len(invalid.modifiers))


def main():
    try:
        for case in (edge_contacts, assemblies_and_empty_geometry, origin_dependencies, ordinary_origin_batch,
                     batch_refusals, alignment_and_distribution, mirror_geometry, agent_json_and_undo,
                     modifiers_in_world_units):
            REPORT["phase"] = case.__name__
            case()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-review.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    print("ANGELO_HELPERS_REVIEW", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
