# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evaluated geometry and transform eligibility shared by the scene helpers."""

from collections import defaultdict
from contextlib import contextmanager

import bpy
import numpy as np
from mathutils import Matrix, Vector

from .helpers_spec import HelperError
from .object_bounds import ELEMENTS, GEOMETRY_TYPES

MESHLIKE = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META"})
OTHER_GEOMETRY = GEOMETRY_TYPES - MESHLIKE
# RNA matrices, mesh coordinates and modifier results are all single precision in Blender.
EVALUATION_ROUND = 32 * np.finfo(np.float32).eps


def require_scene_objects(context, objects):
    """Check identities as well as names, including context-overridden selections."""
    in_scene = set(context.scene.objects)
    in_layer = set(context.view_layer.objects)
    for obj in objects:
        if obj not in in_scene:
            raise HelperError("object_not_in_scene", code="NOT_FOUND", name=obj.name)
        if obj not in in_layer:
            raise HelperError("object_outside_layer", name=obj.name)


def edit_set(context):
    return {obj for obj in context.view_layer.objects if obj.mode == "EDIT"}


class MeshEditSession:
    """Admit the entire edit set before the Object Mode write, then restore its membership."""

    def __init__(self, context, error):
        self.context, self.layer, self.error = context, context.view_layer, error
        self.expected = edit_set(context)
        active = self.layer.objects.active
        if active not in self.expected or any(obj.type != "MESH" or not obj.is_editable or
                                              not obj.data.is_editable or obj.data.override_library is not None
                                              for obj in self.expected):
            raise HelperError(error)

        # Native multi-object entry iterates the visible, selected bases. With no
        # 3D View it uses view-layer visibility instead of Local View or Local Collections.
        needs_selection = {obj for obj in self.expected - {active} if not obj.select_get(view_layer=self.layer)}
        for override in ({"area": None, "region": None, "active_object": active}, {"active_object": active}):
            with context.temp_override(**override):
                if (bpy.ops.object.mode_set.poll() and
                        all(obj.visible_get(view_layer=self.layer) for obj in self.expected) and
                        (not needs_selection or needs_selection.issubset(context.selectable_objects or ()))):
                    self.override = override
                    break
        else:
            raise HelperError("edit_set_not_restorable")

    def leave(self):
        with self.context.temp_override(**self.override):
            if bpy.ops.object.mode_set(mode="OBJECT") != {"FINISHED"} or edit_set(self.context):
                raise HelperError(self.error)

    def enter(self):
        changed = {}
        with self.context.temp_override(**self.override):
            try:
                for obj in self.layer.objects:
                    if obj.type != "MESH":
                        continue
                    selected = obj.select_get(view_layer=self.layer)
                    if selected != (obj in self.expected):
                        changed[obj] = selected
                        obj.select_set(not selected, view_layer=self.layer)
                if bpy.ops.object.mode_set(mode="EDIT") != {"FINISHED"} or edit_set(self.context) != self.expected:
                    raise HelperError(self.error)
            finally:
                for obj, selected in changed.items():
                    obj.select_set(selected, view_layer=self.layer)


def assembly_owners(context, roots, fixed=None):
    """Map descendants to the nearest requested root, including independently moving branches."""
    children = defaultdict(list)
    for obj in bpy.data.objects:
        if obj.parent is not None:
            children[obj.parent].append(obj)
    layer_objects, roots = set(context.view_layer.objects), dict.fromkeys(roots)
    owners = {}
    for root in roots:
        pending = [root]
        while pending:
            obj = pending.pop()
            if obj not in layer_objects:
                raise HelperError("object_outside_layer", name=obj.name)
            if root != fixed:
                require_stable_transform(obj)
            owners[obj] = root
            pending.extend(child for child in children[obj] if child not in roots)
    return owners


def evaluated_instances(depsgraph):
    """Resolve evaluated objects and instances to their original, selectable owner."""
    for instance in depsgraph.object_instances:
        obj = instance.object
        owner = instance.parent.original if instance.is_instance else obj.original
        yield instance, obj, owner


def require_local(id_block, *properties):
    """Preflight fields and IDs Quick Helpers writes. Overrides need an operation-specific policy."""
    if id_block.override_library is not None:
        raise HelperError("library_override", name=id_block.name)
    if not id_block.is_editable or any(id_block.is_property_readonly(prop) for prop in properties):
        raise HelperError("read_only_data", name=id_block.name)


def require_stable_transform(obj):
    """These transforms can be translated or replaced directly at the current frame."""
    animation = obj.animation_data
    if (any(not constraint.mute for constraint in obj.constraints) or obj.rigid_body is not None or
            (animation is not None and (animation.action or animation.drivers or animation.nla_tracks))):
        raise HelperError("controlled_transform", name=obj.name)
    if obj.parent is not None and obj.parent_type != "OBJECT":
        raise HelperError("unsupported_parent", name=obj.name)


def parent_space(obj):
    return obj.parent.matrix_world @ obj.matrix_parent_inverse if obj.parent is not None else Matrix.Identity(4)


def inverse(obj, matrix):
    if not np.isfinite(np.asarray(matrix)).all():
        raise HelperError("singular_transform", name=obj.name)
    try:
        inverted = matrix.inverted()
    except ValueError:
        raise HelperError("singular_transform", name=obj.name) from None
    if not np.isfinite(np.asarray(inverted)).all():
        raise HelperError("singular_transform", name=obj.name)
    return inverted


def translated_location(obj, delta):
    """World translation through the parent frame, preserving all rotation, scale and delta channels."""
    location = obj.location + inverse(obj, parent_space(obj).to_3x3()) @ Vector(delta)
    if not np.isfinite(np.asarray(location)).all():
        raise HelperError("singular_transform", name=obj.name)
    if any(locked and before != after for locked, before, after in zip(obj.lock_location, obj.location, location)):
        raise HelperError("transform_locked", name=obj.name)
    return location


@contextmanager
def write_locations(context, locations):
    """Apply a prepared batch and restore exact RNA channels if writing or verification fails."""
    before = {obj: obj.location.copy() for obj in locations}
    try:
        for obj, location in locations.items():
            obj.location = location
        context.view_layer.update()
        yield
    except Exception:
        for obj, location in before.items():
            obj.location = location
        context.view_layer.update()
        raise


@contextmanager
def evaluated_mesh(owner):
    mesh = owner.to_mesh()
    try:
        yield mesh
    finally:
        owner.to_mesh_clear()


def coordinates(vertices):
    points = np.empty(len(vertices) * 3, dtype=np.float32)
    vertices.foreach_get("co", points)
    return points.reshape(-1, 3)


def triangles(mesh):
    mesh.calc_loop_triangles()
    faces = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", faces)
    return faces.reshape(-1, 3)


def world(points, matrix):
    matrix = np.asarray(matrix, dtype=np.float64)
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def box(points):
    return tuple(points.min(axis=0)), tuple(points.max(axis=0))


def world_points(obj, depsgraph, matrix=None):
    owner = obj.evaluated_get(depsgraph)
    matrix = owner.matrix_world if matrix is None else matrix
    if owner.type in MESHLIKE:
        with evaluated_mesh(owner) as mesh:
            points = coordinates(mesh.vertices) if mesh is not None else ()
        if not len(points):
            raise HelperError("no_evaluated_points", name=obj.name)
    else:
        corners = np.array([tuple(corner) for corner in owner.bound_box], dtype=np.float64)
        points = corners if np.ptp(corners, axis=0).any() else np.zeros((1, 3))
    points = world(points, matrix)
    if not np.isfinite(points).all():
        raise HelperError("nonfinite_geometry", name=obj.name)
    return points


def world_box(obj, depsgraph, matrix=None):
    return box(world_points(obj, depsgraph, matrix))


def assembly_bounds(context, owners, frames=None):
    """Evaluate the union of each root's geometry and instances, optionally in a planned frame."""
    depsgraph = context.evaluated_depsgraph_get()
    reframed = {root: frame @ inverse(root, root.matrix_world) for root, frame in (frames or {}).items()
                if frame != root.matrix_world}
    layer = context.view_layer
    boxes, direct = {}, set()

    def measure(obj, matrix, root):
        if obj.type in MESHLIKE:
            with evaluated_mesh(obj) as mesh:
                if mesh is None or not len(mesh.vertices):
                    return
                points = coordinates(mesh.vertices)
        elif obj.type in OTHER_GEOMETRY:
            points = np.asarray(obj.bound_box, dtype=np.float64)
            elements = ELEMENTS.get(obj.type)
            if elements and not points.any() and not len(getattr(obj.data, elements)):
                return
        else:
            return
        if root in reframed:
            matrix = reframed[root] @ matrix
        points = world(points, matrix)
        if not np.isfinite(points).all():
            raise HelperError("nonfinite_geometry", name=obj.name)
        low, high = points.min(axis=0), points.max(axis=0)
        if root in boxes:
            old_low, old_high = boxes[root]
            low, high = np.minimum(low, old_low), np.maximum(high, old_high)
        boxes[root] = low, high

    for instance, obj, owner in evaluated_instances(depsgraph):
        if owner not in owners:
            continue
        if not instance.is_instance:
            direct.add(owner)
        measure(obj, instance.matrix_world, owners[owner])
    for obj, root in owners.items():
        if obj not in direct:
            if not obj.visible_get(view_layer=layer) and (obj.instance_type != "NONE" or len(obj.particle_systems) or
                                                        any(mod.type == "NODES" for mod in obj.modifiers)):
                raise HelperError("assembly_hidden_instances", name=obj.name)
            evaluated = obj.evaluated_get(depsgraph)
            measure(evaluated, evaluated.matrix_world, root)

    for root in set(owners.values()) - boxes.keys():
        if root.type in MESHLIKE:
            raise HelperError("no_evaluated_points", name=root.name)
        origin = tuple((frames or {}).get(root, root.matrix_world).translation)
        boxes[root] = origin, origin
    return boxes


def matches(actual, expected):
    """Compare read-back at Blender's storage precision, including object/point array shapes."""
    actual, expected = np.asarray(actual), np.asarray(expected)
    return actual.shape == expected.shape and np.allclose(actual, expected,
                                                          rtol=EVALUATION_ROUND, atol=EVALUATION_ROUND)
