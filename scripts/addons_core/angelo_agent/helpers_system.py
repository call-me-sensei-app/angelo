# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers' scene entry points. Operators own Undo and presentation (helpers_ui)."""

from operator import attrgetter

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import helpers_scene as scene, helpers_spec as spec, mesh_transform
from .helpers_origin import place_origin  # noqa: F401  Scene operation entry point.
from .helpers_set_down import set_down  # noqa: F401  Scene operation entry point.
from .helpers_spec import HelperError


def _target(context, target, active, bounds):
    if target == "ACTIVE":
        origin = tuple(active.matrix_world.translation)
        return bounds.get(active, (origin, origin)), origin
    point = tuple(context.scene.cursor.location) if target == "CURSOR" else (0.0, 0.0, 0.0)
    return (point, point), point


def _matched_world(obj, rotation, scale, reference):
    location, own_rotation, own_scale = obj.matrix_world.decompose()
    return Matrix.LocRotScale(location, reference[1] if rotation else own_rotation, reference[2] if scale else own_scale)


def _rotation_property(obj):
    return {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(obj.rotation_mode,
                                                                                       "rotation_euler")


def _write_alignment(context, locations, bases, verify):
    originals = {}
    for obj in bases:
        prop = _rotation_property(obj)
        originals[obj] = prop, tuple(getattr(obj, prop)), obj.scale.copy()
    with scene.write_locations(context, locations):
        try:
            for obj, basis in bases.items():
                obj.matrix_basis = basis
            if bases:
                context.view_layer.update()
            verify()
        except Exception:
            for obj, (prop, rotation, scale) in originals.items():
                setattr(obj, prop, rotation)
                obj.scale = scale
            raise


def alignment_inputs(objects, active, target, axes, rotation, scale):
    """Resolve independent movers and the fixed target, validating writable transforms."""
    if target not in spec.LINE_UP_TARGETS:
        raise HelperError("line_up_target")
    fixed = active if target == "ACTIVE" else None
    if target == "ACTIVE" and active is None:
        raise HelperError("line_up_active")
    if (rotation or scale) and active is None:
        raise HelperError("line_up_match_active")
    if not axes and not (rotation or scale):
        raise HelperError("line_up_no_axes")
    movers = spec.movement_roots(objects, attrgetter("parent"), fixed)
    if not movers:
        raise HelperError("line_up_no_movers")

    ancestor = fixed
    while ancestor is not None:
        scene.require_stable_transform(ancestor)
        ancestor = ancestor.parent
    for obj in movers:
        scene.require_local(obj, "location")
        scene.require_stable_transform(obj)
        if (rotation or scale) and obj != active:
            scene.require_local(obj, "matrix_basis", _rotation_property(obj), "scale")
            # Assigning a matrix basis decomposes and writes all of its transform channels.
            if any((*obj.lock_location, *obj.lock_rotation, *obj.lock_scale, obj.lock_rotation_w)):
                raise HelperError("transform_locked", name=obj.name)
    return movers, fixed


def line_up(context, objects, active=None, target="ACTIVE", axes=("X", "Y", "Z"), anchor_from="CENTER",
            anchor_to=None, rotation=False, scale=False):
    """Resolve independent movers around the fixed active target, then apply the whole alignment."""
    context.view_layer.update()
    movers, fixed = alignment_inputs(objects, active, target, axes, rotation, scale)
    fixed_matrix = fixed.matrix_world.copy() if fixed is not None else None
    reference = active.matrix_world.decompose() if rotation or scale else None
    matrices, matching = {}, set()
    for obj in movers:
        if reference is not None and obj != active:
            matrices[obj] = _matched_world(obj, rotation, scale, reference)
            matching.add(obj)
        else:
            matrices[obj] = obj.matrix_world.copy()
    target_side = anchor_to or anchor_from
    roots = [obj for obj in movers if anchor_from != "ORIGIN"]
    if fixed is not None and target_side != "ORIGIN":
        roots.append(fixed)
    owners = scene.assembly_owners(context, [*movers, *([fixed] if fixed is not None else [])], fixed) if axes else {}
    measured_owners = {obj: root for obj, root in owners.items() if root in roots}
    if axes:
        measured = scene.assembly_bounds(context, measured_owners, matrices) if measured_owners else {}
        goal = _target(context, target, active, measured)
        items = [(measured.get(obj), tuple(matrix.translation)) for obj, matrix in matrices.items()]
        moves = spec.line_up_moves(items, goal, axes, anchor_from, anchor_to)
    else:
        moves = [(0.0, 0.0, 0.0)] * len(movers)

    locations, bases = {}, {}
    for obj, move in zip(movers, moves):
        matrix = matrices[obj]
        matrix.translation = matrix.translation + Vector(move)
        if obj in matching:
            basis = scene.inverse(obj, scene.parent_space(obj)) @ matrix
            if not scene.matches(Matrix.LocRotScale(*basis.decompose()), basis):
                raise HelperError("line_up_shear", name=obj.name)
            bases[obj] = basis
            locations[obj] = obj.location.copy()  # Captured by the location transaction as well.
        else:
            locations[obj] = scene.translated_location(obj, move)

    def verify():
        measured = scene.assembly_bounds(context, measured_owners) if measured_owners else {}
        if fixed is not None and (not scene.matches(fixed.matrix_world, fixed_matrix) or
                                 (axes and not scene.matches(_target(context, target, active, measured)[0], goal[0]))):
            raise HelperError("line_up_verify", name=fixed.name)
        for obj, matrix in matrices.items():
            if not scene.matches(obj.matrix_world, matrix):
                raise HelperError("line_up_verify", name=obj.name)
            if axes:
                bounds = measured.get(obj)
                for axis in axes:
                    index = spec.AXES.index(axis.upper())
                    actual = spec.anchor(bounds, obj.matrix_world.translation, index, anchor_from)
                    expected = spec.anchor(*goal, index, anchor_to or anchor_from)
                    if not scene.matches(actual, expected):
                        raise HelperError("line_up_verify", name=obj.name)

    _write_alignment(context, locations, bases, verify)
    return {"objects": [{"object": obj.name, "moved": [round(c, 6) for c in move]} for obj, move in zip(movers, moves)],
            "target": active.name if target == "ACTIVE" else target, "axes": sorted(a.upper() for a in axes),
            "anchor": anchor_from, "anchor_to": anchor_to or anchor_from}


def distribution_inputs(objects):
    movers = spec.movement_roots(objects, attrgetter("parent"))
    if len(movers) < 3:
        raise HelperError("distribute_no_movers")
    for obj in movers:
        scene.require_local(obj, "location")
        scene.require_stable_transform(obj)
    return movers


def distribute(context, objects, axis="X", anchor_from="GAPS"):
    context.view_layer.update()
    movers = distribution_inputs(objects)
    owners = scene.assembly_owners(context, movers)
    measured = scene.assembly_bounds(context, owners)
    items = [(measured[obj], tuple(obj.matrix_world.translation)) for obj in movers]
    moves, spacing = spec.distribute_moves(items, axis, anchor_from)
    locations = {obj: scene.translated_location(obj, move) for obj, move in zip(movers, moves)}
    with scene.write_locations(context, locations):
        measured = scene.assembly_bounds(context, owners)
        for obj, move, (bounds, origin) in zip(movers, moves, items):
            if not scene.matches(measured[obj], np.asarray(bounds) + move) or not scene.matches(
                    obj.matrix_world.translation, np.asarray(origin) + move):
                raise HelperError("distribute_verify", name=obj.name)
    return {"objects": [{"object": obj.name, "moved": [round(c, 6) for c in move]} for obj, move in zip(movers, moves)],
            "axis": axis.upper(), "anchor": spacing, "requested_anchor": anchor_from}


def _live_mirror(context, objects, index, active, point):
    empty, added = None, []
    try:
        if active is None:
            empty = bpy.data.objects.new("Mirror Centre", None)
            empty.empty_display_type = "SPHERE"
            empty.empty_display_size = 0.1
            empty.location = point
            context.scene.collection.objects.link(empty)
        for obj in objects:
            modifier = obj.modifiers.new("Mirror Across", "MIRROR")
            if modifier is None:
                raise HelperError("modifier_add_failed", name=obj.name)
            added.append((obj, modifier))
            modifier.use_axis = tuple(axis == index for axis in range(3))
            modifier.mirror_object = active if active is not None else empty
        return [{"object": obj.name, "modifier": modifier.name} for obj, modifier in added], (active or empty).name
    except Exception:
        for obj, modifier in reversed(added):
            obj.modifiers.remove(modifier)
        if empty is not None:
            bpy.data.objects.remove(empty, do_unlink=True)
        raise


def _copy_sources(context, objects):
    in_scene = {context.scene.collection, *context.scene.collection.children_recursive}
    sources = {}
    for obj in objects:
        if obj.children:
            raise HelperError("mirror_copy_children", name=obj.name)
        if obj.modifiers:
            raise HelperError("mirror_copy_modifier", name=obj.name, modifier=obj.modifiers[0].name)
        scene.require_stable_transform(obj)
        if obj.instance_type != "NONE":
            raise HelperError("mirror_copy_instances", name=obj.name)
        keys = obj.data.shape_keys
        if keys is not None and keys.animation_data is not None and keys.animation_data.drivers:
            raise HelperError("mirror_key_drivers", name=obj.name)
        collections = [collection for collection in obj.users_collection if collection in in_scene]
        if not collections:
            raise HelperError("mirror_no_collection", name=obj.name)
        for collection in collections:
            scene.require_local(collection)
        sources[obj] = collections
    return sources


def _copy_plan(context, sources, reflect):
    depsgraph = context.evaluated_depsgraph_get()
    plans = []
    for obj, collections in sources.items():
        expected = scene.world_points(obj, depsgraph, matrix=reflect @ obj.matrix_world)
        # Store a positive TRS on the new unparented object. Put the remaining
        # reflection and any shear in the mesh, where Blender can represent it exactly.
        desired = reflect @ obj.matrix_world
        location, rotation, scale = desired.decompose()
        frame = Matrix.LocRotScale(location, rotation, tuple(abs(value) for value in scale))
        local = scene.inverse(obj, frame) @ desired
        plans.append((obj, collections, frame, local, expected))
    return plans


def _mirrored_copies(context, plans):
    made, meshes = {}, []
    try:
        for obj, collections, frame, local, _expected in plans:
            copy = obj.copy()
            made[obj] = copy
            mesh = obj.data.copy()
            meshes.append(mesh)
            copy.data = mesh
            if obj.data.shape_keys is not None and (mesh.shape_keys is None or mesh.shape_keys == obj.data.shape_keys):
                raise HelperError("mirror_copy_verify", name=obj.name)
            mesh_transform.bake(mesh, local, shape_keys=True)
            copy.name = obj.name + " Mirrored"
            copy.parent = None
            copy.matrix_parent_inverse.identity()
            copy.delta_location = (0.0, 0.0, 0.0)
            copy.delta_rotation_euler = (0.0, 0.0, 0.0)
            copy.delta_rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            copy.delta_scale = (1.0, 1.0, 1.0)
            copy.matrix_basis = frame
            for collection in collections:
                collection.objects.link(copy)
        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        for obj, _collections, _frame, _local, expected in plans:
            copy = made[obj]
            if copy.matrix_world.determinant() <= 0 or not scene.matches(scene.world_points(copy, depsgraph), expected):
                raise HelperError("mirror_copy_verify", name=obj.name)
    except Exception:
        for copy in made.values():
            bpy.data.objects.remove(copy, do_unlink=True)
        for mesh in meshes:
            bpy.data.meshes.remove(mesh)
        raise
    return [{"object": obj.name, "copy": copy.name} for obj, copy in made.items()]


def mirror_inputs(context, objects, axis, centre, method, active):
    objects = list(dict.fromkeys(objects))
    if centre == "AUTO":
        centre = "ACTIVE" if active is not None and active in objects and len(objects) > 1 else "WORLD"
    if centre not in spec.MIRROR_CENTRES or method not in spec.MIRROR_METHODS or axis.upper() not in spec.AXES:
        raise HelperError("mirror_options")
    if centre == "ACTIVE" and active is None:
        raise HelperError("mirror_active")
    active = active if centre == "ACTIVE" else None
    objects = [obj for obj in objects if obj != active]
    if not objects:
        raise HelperError("mirror_no_objects")
    for obj in objects:
        if obj.type != "MESH" or obj.mode != "OBJECT":
            raise HelperError("mirror_object_type", name=obj.name)
        scene.require_local(obj)
        scene.inverse(obj, obj.matrix_world)

    if active is not None:
        matrix = active.matrix_world
        basis, point = [tuple(column) for column in matrix.to_3x3().col], tuple(matrix.translation)
    else:
        basis = None
        point = tuple(context.scene.cursor.location) if centre == "CURSOR" else (0.0, 0.0, 0.0)
    reflect = Matrix(spec.reflection(axis, point, basis))
    if method == "LIVE" and active is None:
        scene.require_local(context.scene)
        scene.require_local(context.scene.collection)
    sources = _copy_sources(context, objects) if method == "COPY" else None
    return objects, active, centre, point, reflect, sources


def mirror_across(context, objects, axis="X", centre="ACTIVE", method="LIVE", active=None):
    context.view_layer.update()
    objects, active, centre, point, reflect, sources = mirror_inputs(context, objects, axis, centre, method, active)
    if method == "LIVE":
        made, centre_name = _live_mirror(context, objects, spec.AXES.index(axis.upper()), active, point)
    else:
        made = _mirrored_copies(context, _copy_plan(context, sources, reflect))
        centre_name = active.name if active is not None else centre
    return {"objects": made, "method": method, "axis": axis.upper(), "centre": centre_name}


def local_modifier_size(obj, depsgraph):
    """Largest evaluated world extent expressed in local units at the greatest world stretch."""
    low, high = scene.world_box(obj, depsgraph)
    linear = np.asarray(obj.evaluated_get(depsgraph).matrix_world, dtype=np.float64)[:3, :3]
    stretch = np.linalg.norm(linear, ord=2)
    if not stretch:
        raise HelperError("singular_transform", name=obj.name)
    return max(np.subtract(high, low)) / stretch


def require_solidify_frame(obj):
    linear = np.asarray(obj.matrix_world, dtype=np.float64)[:3, :3]
    if not np.isfinite(linear).all():
        raise HelperError("singular_transform", name=obj.name)
    stretch = np.linalg.svd(linear, compute_uv=False)
    if stretch[-1] <= np.finfo(np.float32).eps * stretch[0]:
        raise HelperError("solidify_collapsed", name=obj.name)
