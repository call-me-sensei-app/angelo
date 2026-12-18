# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geometry and selection evidence for the scene-level Quick Helpers declarations."""

from . import helpers_spec as spec


def _snapshot_objects(holders):
    import bpy

    context = bpy.context
    target = holders["target"]
    layer = context.view_layer
    in_layer = layer is not None and layer.objects.get(target.name) == target
    selection = list(context.selected_objects) if in_layer else []
    active = context.active_object if in_layer else None
    objects = [target, *holders["handles"].values(), *holders["created"], *selection]
    if active is not None:
        objects.append(active)
    return context if in_layer else None, dict.fromkeys(objects), selection, active


def mirror_facts(holders):
    """Read the live selection only in the snapshot's own view layer."""
    from . import helpers_scene as scene

    context, objects, selection, active = _snapshot_objects(holders)
    facts = {}
    for obj in objects:
        frame = obj.matrix_world
        row = {"identity": obj.session_uid, "location": list(frame.translation),
               "basis": [list(column) for column in frame.to_3x3().col], "determinant": frame.determinant()}
        if obj.type == "MESH":
            mesh = obj.data
            keys = mesh.shape_keys.key_blocks if mesh.shape_keys is not None else ()
            row.update(mesh=mesh.session_uid, points=scene.world(scene.coordinates(mesh.vertices), frame).tolist(),
                       keys={key.name: scene.world(scene.coordinates(key.points), frame).tolist() for key in keys},
                       uv_maps=[layer.name for layer in mesh.uv_layers],
                       edges=sorted(sorted(edge.vertices) for edge in mesh.edges),
                       faces=[list(face.vertices) for face in mesh.polygons])
        facts[obj.name] = row
    return {"mirror_geometry": facts, "mirror_selection": [obj.name for obj in selection],
            "mirror_active": active.name if active is not None else None,
            "mirror_cursor": list(context.scene.cursor.location) if context is not None else None}


TIDY_METRICS = {"merge": "doubled_points", "degenerate": "degenerate_parts", "duplicate_faces": "repeated_faces",
                "loose": "loose_parts", "straight": "straight_points", "normals": "flipped_faces"}


def tidy_facts(holders, *, distance=spec.MERGE_DISTANCE):
    """Measure the remaining eligible work on detached BMeshes without touching the snapshot's objects."""
    from . import helpers_scene as scene, helpers_tidy as tidy
    from .helpers_tidy_data import distance_frame, has_custom_normals, read_mesh, strip_bmesh_custom_normals

    context, objects, selection, _active = _snapshot_objects(holders)
    if context is None:
        return {"tidy_geometry": {}, "tidy_selection": []}
    units = context.scene.unit_settings
    metres_per_unit = units.scale_length if units.system != "NONE" else 1.0
    facts = {}
    for obj in objects:
        if obj.type != "MESH" or obj.mode != "OBJECT":
            continue
        mesh = obj.data
        points = scene.world(scene.coordinates(mesh.vertices), obj.matrix_world) * metres_per_unit
        bm = read_mesh(mesh)
        try:
            row = {"identity": mesh.session_uid, "points": len(bm.verts), "faces": len(bm.faces), "edges": len(bm.edges),
                   "open_edges": sum(len(edge.link_faces) != 2 for edge in bm.edges),
                   "has_custom_normals": has_custom_normals(mesh, bm),
                   "surface": (points.tolist(), scene.triangles(mesh).tolist()), "distance": distance}
            if tidy._protected(mesh, bm, clear_custom_normals=True) is None:
                for step, field in TIDY_METRICS.items():
                    trial = bm.copy()
                    try:
                        strip_bmesh_custom_normals(trial)
                        amount, linear = distance_frame(context, obj, distance) if step in ("merge", "degenerate") \
                            else (distance, None)
                        row[field] = tidy.tidy_bmesh(trial, (step,), amount, False, linear, obj)["steps"][step]
                    except spec.HelperError:
                        continue
                    finally:
                        trial.free()
        finally:
            bm.free()
        facts[obj.name] = {"identity": obj.session_uid, "mesh": row}
    return {"tidy_geometry": facts, "tidy_selection": [obj.name for obj in selection if obj.type == "MESH"]}


def _triangles(points, faces):
    return {tuple(sorted(tuple(points[index]) for index in face)) for face in faces}


def _surface_within(unmatched, target, origin, tolerance):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.geometry import closest_point_on_tri

    def rebase(point):
        return Vector(tuple(p - o for p, o in zip(point, origin)))

    target_points, target_faces = target
    points = [rebase(point) for point in target_points]
    tree = BVHTree.FromPolygons(points, target_faces, all_triangles=True)
    for face in unmatched:
        pending = [tuple(map(rebase, face))]
        while pending:
            a, b, c = pending.pop()
            center = (a + b + c) / 3
            _position, _normal, index, error = tree.find_nearest(center)
            if error is None or error > tolerance:
                return False
            opposite = tuple(points[i] for i in target_faces[index])
            # The distance to a triangle is convex. Bounds at all three vertices
            # against this one target triangle cover the whole source triangle.
            if all((point - closest_point_on_tri(point, *opposite)).length <= tolerance for point in (a, b, c)):
                continue
            if error + max((point - center).length for point in (a, b, c)) <= tolerance:
                continue   # Distance to the target surface is 1-Lipschitz.
            first, second, other = max(((a, b, c), (b, c, a), (c, a, b)),
                                       key=lambda side: (side[0] - side[1]).length_squared)
            middle = (first + second) / 2
            if middle == first or middle == second:
                return False  # This BVH's precision cannot verify the remaining patch.
            pending.extend(((first, middle, other), (middle, second, other)))
    return True


def same_surface(before, after, tolerance):
    """Compare surface coverage in both directions, allowing retriangulation and redundant faces."""
    from math import isfinite

    old_points, old_faces = before
    new_points, new_faces = after
    if not all(isfinite(value) for points in (old_points, new_points) for point in points for value in point):
        return False
    if not old_faces or not new_faces:
        # Without a surface, a topology-changing result needs its own wire/point proof.
        return not old_faces and not new_faces and old_points == new_points
    old = _triangles(old_points, old_faces)
    new = _triangles(new_points, new_faces)
    origin = old_points[old_faces[0][0]]
    return all(not (unmatched := source - other) or
               _surface_within(unmatched, target, origin, tolerance)
               for source, other, target in ((old, new, after), (new, old, before)))


def same_welded_points(before, after, distance):
    """Each survivor was present before, and each removed point reaches a survivor."""
    from collections import Counter
    from math import dist, isfinite

    old = Counter(map(tuple, before))
    new = Counter(map(tuple, after))
    if new - old or not new or any(not isfinite(value) for point in old for value in point):
        return False
    removed = (old - new).keys() - new.keys()
    return all(any(dist(point, survivor) < distance for survivor in new) for point in removed)
