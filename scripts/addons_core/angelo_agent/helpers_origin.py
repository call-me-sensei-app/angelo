# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Place Origin's eligibility, coordinate edits, and preservation checks."""

from contextlib import contextmanager

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import helpers_scene as scene, helpers_spec as spec
from .helpers_origin_motion import preserves_absolute_motion, preserves_relative_motion
from .helpers_spec import HelperError

# These modifiers work on local differences, distances or topology. Other stacks may use
# local coordinates, the object origin or external transforms, even when disabled in the viewport.
ORIGIN_INDEPENDENT = frozenset({"BEVEL", "SUBSURF", "SOLIDIFY", "TRIANGULATE", "WEIGHTED_NORMAL"})


def _selected_center(obj):
    import bmesh

    if obj.type == "MESH" and obj.mode == "EDIT":
        vertices = [vertex.co for vertex in bmesh.from_edit_mesh(obj.data).verts if vertex.select and not vertex.hide]
        if vertices:
            return tuple(obj.matrix_world @ (sum(vertices, Vector()) / len(vertices)))
    raise HelperError("origin_object_no_selection", name=obj.name)


def _origin_data(obj):
    scene.require_local(obj, "location")
    scene.require_stable_transform(obj)
    if obj.type not in {"MESH", "EMPTY"} or obj.instance_type != "NONE":
        raise HelperError("origin_object_type", name=obj.name)
    if obj.type == "EMPTY":
        return None
    mesh = obj.data
    scene.require_local(mesh)
    if mesh.users - int(mesh.use_fake_user) > 1:
        raise HelperError("origin_shared_mesh", name=obj.name)
    if mesh.shape_keys is not None:
        scene.require_local(mesh.shape_keys)
    for modifier in obj.modifiers:
        if modifier.type not in ORIGIN_INDEPENDENT:
            raise HelperError("origin_modifier", name=obj.name, modifier=modifier.name)
    return mesh


def _check_users(objects):
    if not objects:
        return
    for obj, users in bpy.data.user_map(subset=set(objects)).items():
        for user in users:
            if user == obj or isinstance(user, (bpy.types.Scene, bpy.types.Collection)):
                continue
            if isinstance(user, bpy.types.Object) and user.parent == obj:
                # Parenting alone is compensated. A child can also depend on the origin through another path.
                animation = user.animation_data
                if (not user.constraints and not (animation and animation.drivers) and
                        all(modifier.type in ORIGIN_INDEPENDENT for modifier in user.modifiers)):
                    continue
            raise HelperError("origin_dependency", name=obj.name, dependent=user.name)


def _mesh_coordinates(mesh):
    arrays = [mesh.vertices]
    if mesh.shape_keys is not None:
        arrays.extend(key.points for key in mesh.shape_keys.key_blocks)
    return [(vertices, scene.coordinates(vertices)) for vertices in arrays]


def _edges(mesh):
    endpoints = np.empty(2 * len(mesh.edges), dtype=np.int32)
    mesh.edges.foreach_get("vertices", endpoints)
    return endpoints.reshape(-1, 2)


def _evaluated_geometry(obj, depsgraph):
    owner = obj.evaluated_get(depsgraph)
    with scene.evaluated_mesh(owner) as mesh:
        if mesh is None or not len(mesh.vertices):
            raise HelperError("no_evaluated_points", name=obj.name)
        points = scene.coordinates(mesh.vertices).astype(np.float64)
        edges, faces = _edges(mesh), scene.triangles(mesh)
    if not np.isfinite(points).all():
        raise HelperError("nonfinite_geometry", name=obj.name)
    return points, edges, faces, np.asarray(owner.matrix_world, dtype=np.float64)


def _preserves_points(expected, actual, stored=None):
    if actual.shape != expected.shape or not np.isfinite(actual).all():
        return False
    if not len(expected):
        return True
    extent = np.ptp(expected, axis=0)
    error = actual - expected
    # Bound absolute drift by the mesh size. Check variation per axis as well, so
    # a thin feature cannot disappear within the tolerance of the longest axis.
    # Each axis also allows the float32 storage rounding of the coordinates written
    # (half a unit in the last place each, so their spread is at most one): a flat
    # mesh keyed 0.01 off its plane at Z = 10 is ordinary, not lost (review r5).
    # Collapse is still caught by _keeps_nondegenerate_elements, lost or reversed
    # key motion by _check_key_deformations.
    size = extent.max()
    numerical = 32 * np.finfo(np.float64).eps * size
    storage = 0 if stored is None else np.finfo(np.float32).eps * np.max(abs(stored), axis=0)
    return (np.max(abs(error)) <= scene.EVALUATION_ROUND * size and   # Never widened: a tiny mesh far away still refuses.
            (np.ptp(error, axis=0) <= scene.EVALUATION_ROUND * extent + numerical + storage).all())


def _keeps_nondegenerate_elements(original, translated, edges, faces):
    """Small edges and faces can collapse within the tolerance of a much larger mesh."""
    coincident = edges[(translated[edges[:, 0]] == translated[edges[:, 1]]).all(axis=1)]
    if (original[coincident[:, 0]] != original[coincident[:, 1]]).any():
        return False

    def has_area(points, triangles):
        a, b, c = points[triangles.T]
        return (np.cross(b - a, c - a) != 0).any(axis=1)

    collapsed = faces[~has_area(translated, faces)]
    return not has_area(original, collapsed).any()


def _check_key_deformations(obj, arrays, shifted):
    keys = obj.data.shape_keys
    if keys is None:
        return
    by_key = {key: (old[1], new[1]) for key, old, new in zip(keys.key_blocks, arrays[1:], shifted[1:])}
    if keys.use_relative:
        relationships = ((key, reference) for key in by_key
                         for reference in {keys.reference_key, key.relative_key} - {key, None})
    else:
        ordered = sorted(by_key, key=lambda key: key.frame)
        relationships = zip(ordered[1:], ordered)
    for key, reference in relationships:
        original, stored = (points.astype(np.float64) for points in by_key[key])
        before, after = (points.astype(np.float64) for points in by_key[reference])
        delta, rounded = original - before, stored - after
        # Both translated coordinates round independently on storage. The
        # relative bound also covers the arithmetic used to form their delta.
        info = np.finfo(np.float32)
        rounding = (info.eps / 2) * (abs(stored) + abs(after)) + info.smallest_subnormal
        tolerance = rounding + scene.EVALUATION_ROUND * abs(delta)
        lost = (delta != 0) & (np.sign(delta) != np.sign(rounded))
        if lost.any() or (abs(delta - rounded) > tolerance).any():
            raise HelperError("origin_precision", name=obj.name)
    # Storage can preserve both endpoints while Blender rounds a partial pose
    # back to its starting coordinate in the translated local frame.
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        if keys.use_relative:
            preserves_motion = preserves_relative_motion(obj, keys.reference_key, by_key)
        else:
            preserves_motion = preserves_absolute_motion(keys.eval_time, ordered, by_key)
    if not preserves_motion:
        raise HelperError("origin_precision", name=obj.name)


def _shifted_coordinates(obj, arrays, offset):
    edges, faces = _edges(obj.data), scene.triangles(obj.data)
    shifted_arrays = []
    for vertices, points in arrays:
        original = points.astype(np.float64)
        with np.errstate(over="ignore", invalid="ignore"):
            shifted = (original - offset).astype(np.float32)
        stored = shifted.astype(np.float64)
        if (len(points) != len(obj.data.vertices) or not _preserves_points(original, stored + offset, stored) or
                not _keeps_nondegenerate_elements(original, stored, edges, faces)):
            raise HelperError("origin_precision", name=obj.name)
        shifted_arrays.append((vertices, shifted))
    _check_key_deformations(obj, arrays, shifted_arrays)
    return shifted_arrays


def _update_mesh(mesh):
    mesh.update()
    if mesh.shape_keys is not None:
        mesh.shape_keys.update_tag()


def origin_inputs(context, objects, where):
    """Check the mode and every requested object's data and selected-point input."""
    if not objects:
        raise HelperError("origin_no_objects")
    if where not in spec.ORIGINS:
        raise HelperError("origin_where")
    if where == "SELECTION" and context.mode != "EDIT_MESH":
        raise HelperError("origin_no_selection")
    inputs = {}
    for obj in dict.fromkeys(objects):
        mesh = _origin_data(obj)
        inputs[obj] = mesh, _selected_center(obj) if where == "SELECTION" else None
    return inputs


class OriginPlan:
    """Prepare the entire batch in the person's mode. Only apply() writes any data."""

    def __init__(self, context, objects, where, cursor=None, bounds=None):
        inputs = origin_inputs(context, objects, where)
        self.context, self.where = context, where
        self.edited = context.mode == "EDIT_MESH"
        self.locations, self.matrices, self.geometry, self.offsets, self.children = {}, {}, {}, {}, {}
        depsgraph = context.evaluated_depsgraph_get()
        cursor = context.scene.cursor.location if cursor is None else cursor
        for obj, (mesh, selection) in inputs.items():
            matrix = obj.matrix_world.copy()
            if mesh is not None:
                self.geometry[obj] = _evaluated_geometry(obj, depsgraph)
                points, _edges_before, _faces, frame = self.geometry[obj]
                measured = scene.box(scene.world(points, frame))
            else:
                measured = (matrix.translation,) * 2
            point = Vector(spec.origin_point(where, bounds[obj] if bounds is not None else measured, selection, cursor))
            delta = point - matrix.translation
            local = scene.inverse(obj, matrix.to_3x3()) @ delta
            self.locations[obj] = scene.translated_location(obj, delta)
            self.matrices[obj] = matrix @ Matrix.Translation(local)
            if local.length_squared:
                self.offsets[obj] = local

        _check_users(self.offsets)
        layer_objects = set(context.view_layer.objects)
        for obj, offset in self.offsets.items():
            for child in obj.children:
                if child not in layer_objects:
                    raise HelperError("origin_child_outside_layer", name=obj.name, dependent=child.name)
                scene.require_local(child, "matrix_parent_inverse")
                scene.require_stable_transform(child)
                before = child.matrix_parent_inverse.copy()
                after = Matrix.Translation(-offset) @ before
                self.children[child] = (before, after, child.matrix_world.copy())

    def _verify(self):
        depsgraph = self.context.evaluated_depsgraph_get()
        for obj, expected in self.matrices.items():
            if not scene.matches(obj.matrix_world, expected):
                raise HelperError("origin_verify", name=obj.name)
            if obj in self.geometry:
                points, edges, faces, frame = _evaluated_geometry(obj, depsgraph)
                before_points, before_edges, before_faces, before_frame = self.geometry[obj]
                # Rebase in the original object's local frame, subtracting translations
                # before transforming points so a distant world origin cannot mask damage.
                try:
                    original_axes = np.linalg.inv(before_frame[:3, :3])
                except np.linalg.LinAlgError:
                    raise HelperError("origin_verify", name=obj.name) from None
                linear = original_axes @ frame[:3, :3]
                offset = original_axes @ (frame[:3, 3] - before_frame[:3, 3])
                if (not _preserves_points(before_points, points @ linear.T + offset, points @ linear.T) or
                        not np.array_equal(edges, before_edges) or not np.array_equal(faces, before_faces) or
                        not _keeps_nondegenerate_elements(before_points, points, edges, faces)):
                    raise HelperError("origin_verify", name=obj.name)
        for child, (_before, _after, expected) in self.children.items():
            if child not in self.matrices and not scene.matches(child.matrix_world, expected):
                raise HelperError("origin_verify", name=child.name)

    @contextmanager
    def apply(self):
        edit = scene.MeshEditSession(self.context, "origin_mode") if self.edited else None
        if edit is not None:
            edit.leave()
        originals = {}
        writing = False
        locations = {obj: obj.location.copy() for obj in self.locations}
        try:
            # Leaving Edit Mode flushes the BMesh. Record the exact flushed coordinates for rollback.
            originals = {obj.data: _mesh_coordinates(obj.data) for obj in self.offsets if obj.type == "MESH"}
            shifted = {obj.data: _shifted_coordinates(obj, originals[obj.data], np.asarray(offset, dtype=np.float64))
                       for obj, offset in self.offsets.items() if obj.type == "MESH"}
            writing = True
            for mesh, arrays in shifted.items():
                for vertices, points in arrays:
                    vertices.foreach_set("co", points.ravel())
                _update_mesh(mesh)
            for child, (_before, after, _world) in self.children.items():
                child.matrix_parent_inverse = after
            for obj, location in self.locations.items():
                obj.location = location
            if edit is not None:
                edit.enter()
            self.context.view_layer.update()
            self._verify()
            yield
        except Exception:
            if edit is not None and self.context.mode == "EDIT_MESH":
                edit.leave()
            if writing:
                for mesh, arrays in originals.items():
                    for vertices, points in arrays:
                        vertices.foreach_set("co", points.ravel())
                    _update_mesh(mesh)
                for obj, location in locations.items():
                    obj.location = location
                for child, (before, _after, _world) in self.children.items():
                    child.matrix_parent_inverse = before
                self.context.view_layer.update()
            if edit is not None:
                edit.enter()
            raise


def place_origin(context, objects, where, cursor=None):
    context.view_layer.update()
    plan = OriginPlan(context, objects, where, cursor)
    with plan.apply():
        moved = [{"object": obj.name, "origin": [round(c, 6) for c in matrix.translation]}
                 for obj, matrix in plan.matrices.items()]
    return {"objects": moved, "where": where}
