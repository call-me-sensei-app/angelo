# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers r5 regressions through Blender's operators. Writes helpers-r5.json."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import traceback
from fractions import Fraction
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Matrix

from angelo_agent import helpers_set_down  # noqa: E402
from test_blender_helpers import OUT, TOL, add, fresh, low_z, select, world  # noqa: E402
from test_blender_helpers_review import call, empty, mesh_object, names, refuses  # noqa: E402

REPORT = {"phase": "start", "success": False, "checks": {}, "shell_work": {}}
MERGE_ONLY = dict(merge=True, degenerate=False, duplicate_faces=False, loose=False, straight=False, normals=False)
INTERIOR = tuple(i / 8 for i in range(1, 8))


def check(name, passed):
    REPORT["checks"][name] = bool(passed)


def _affine_pair(name, rows, points):
    obj = mesh_object(name, points)
    obj.parent = empty("Affine frame")
    # Storing the matrix here avoids decomposing its shear into transform channels.
    matrix = Matrix([(*row, 0) for row in rows] + [(0, 0, 0, 1)])
    obj.matrix_parent_inverse = matrix
    select([obj])
    bpy.context.view_layer.update()
    assert bpy.context.mode == "OBJECT" and obj.data.users == 1
    assert np.array_equal(np.asarray(obj.matrix_world), np.asarray(matrix))
    assert tuple(tuple(vertex.co) for vertex in obj.data.vertices) == tuple(points)
    assert not obj.data.edges and not obj.data.polygons
    return obj


def _gap_squared(obj):
    a, b = (vertex.co for vertex in obj.data.vertices)
    delta = [Fraction(y) - Fraction(x) for x, y in zip(a, b)]
    return sum(sum(Fraction(x) * y for x, y in zip(row, delta)) ** 2 for row in obj.matrix_world.to_3x3())


def _straddling_pair(exact, rounded):
    # Split a gap between the two cutoffs across four stored float32 coordinates.
    remainder = (exact + rounded) / 2
    terms = []
    for _ in range(4):
        term = float(np.float32(float(remainder)))
        terms.append(term)
        remainder -= Fraction(term)
    x, y, z, tail = terms
    return (0, 0, -tail), (x, y, z)


def weld_at_scaled_cutoffs():
    units = fresh().unit_settings
    units.system = "METRIC"
    for label, scale in (("review", 3), ("foot", 0.3048), ("kilometre", 1000)):
        units.scale_length = scale
        assert units.system == "METRIC" and units.scale_length == float(np.float32(scale))
        exact = 1 / Fraction(units.scale_length)
        rounded = Fraction(float(exact))
        if label == "review":
            points = ((0, 0, 0), tuple(map(float.fromhex, ("0x1.555554p-2", "0x1.555554p-26", "0x1.5p-50"))))
            pivot = 2 ** -30
        else:
            points = _straddling_pair(exact, rounded)
            pivot = 2 ** -35
        obj = _affine_pair(label, ((1, 1, 1), (0, pivot, 0), (0, 0, pivot)), points)
        gap = _gap_squared(obj)
        assert min(exact, rounded) ** 2 < gap < max(exact, rounded) ** 2
        expected = 1 if gap < exact ** 2 else 2
        check("weld_exact_units_" + label,
              call(bpy.ops.angelo.tidy_mesh, objects=names(obj), distance=1.0, **MERGE_ONLY)
              and len(obj.data.vertices) == expected)


def _weld_tiny_pivot(obj):
    # Include the ordinary Dissolve step. With no edges its native edit is empty.
    try:
        return call(bpy.ops.angelo.tidy_mesh, objects=names(obj), distance=2 ** -22,
                    **dict(MERGE_ONLY, degenerate=True)) and len(obj.data.vertices) == 1
    except RuntimeError as error:
        if "has a singular transform" not in str(error):
            raise
        return False


def weld_rank():
    units = fresh().unit_settings
    units.system = "NONE"
    assert units.system == "NONE"
    pivot = 2 ** -80
    rows = ((pivot, 0, 0), (1, 1, 0), (0, 0, 1))
    points = ((0, 0, 0), (1, -1, 0))
    real = _affine_pair("Tiny pivot", rows, points)
    rounded = _affine_pair("Tiny pivot with rounded stretch", rows, points)
    assert pivot != 0 and 0 < _gap_squared(real) == _gap_squared(rounded) == Fraction(pivot) ** 2 < (2 ** -22) ** 2
    check("weld_tiny_pivot", _weld_tiny_pivot(real))

    original_svd = np.linalg.svd
    used = []

    def rounded_stretch(linear, *args, **kwargs):
        if kwargs.get("compute_uv") is False and np.array_equal(linear, rows):
            # LAPACK builds can differ on this bidiagonal reduction. Exercise the
            # rounded-zero path on every platform with the real operator and matrix.
            used.append(True)
            return np.array((2 ** 0.5, 1, 0))
        return original_svd(linear, *args, **kwargs)

    with patch.object(np.linalg, "svd", rounded_stretch):
        check("weld_tiny_pivot_survives_rounded_zero_stretch", _weld_tiny_pivot(rounded) and bool(used))

    singular = _affine_pair("Zero pivot", ((0, 0, 0), rows[1], rows[2]), points)
    assert _gap_squared(singular) == 0
    check("weld_exactly_singular_frame_refuses", refuses(bpy.ops.angelo.tidy_mesh, "has a singular transform",
          objects=names(singular), distance=2 ** -22, **MERGE_ONLY) and len(singular.data.vertices) == 2)


def _key_pose(obj, detail, weight):
    keys = obj.data.shape_keys
    if keys.use_relative:
        detail.value = weight
        assert detail.value == weight
    else:
        keys.eval_time = keys.reference_key.frame + weight * (detail.frame - keys.reference_key.frame)
    bpy.context.view_layer.update()
    return np.array([tuple(point) for point in world(obj)[0]])


def _stored_points(obj, basis, detail):
    return np.array([[tuple(point.co) for point in source] for source in (obj.data.vertices, basis.points, detail.points)])


def _origin_case(label, relative, axis, cursor, displacement, keep, *, witness=0.25,
                 limits=(0, 1), current=0, span=1, group_weight=None):
    active_scene = fresh()
    obj = mesh_object("Keyed triangle", [(0, 0, 0), (span, 0, 0), (0, span, 0)], [(0, 1, 2)])
    select([obj])
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    keys = obj.data.shape_keys
    keys.use_relative = relative
    if not relative:
        keys.eval_time = 12.5  # 0.125 in key.cc's units makes the test fractions exact.
    detail = obj.shape_key_add(name="Motion", from_mix=False)
    detail.points[0].co[axis] = displacement
    detail.slider_min, detail.slider_max = limits
    obj.active_shape_key_index, obj.show_only_shape_key = 0, False
    if group_weight is not None:
        mask = obj.vertex_groups.new(name="Partial influence")
        mask.add([0], group_weight, "REPLACE")
        detail.vertex_group = mask.name
        assert mask.weight(0) == group_weight
    assert bpy.context.mode == "OBJECT" and obj.data.users == 1 and obj.data.polygons[0].area > 0
    assert len(keys.key_blocks) == 2 and keys.reference_key == basis and keys.use_relative == relative
    assert (detail.slider_min, detail.slider_max) == limits and not detail.mute
    if relative:
        assert detail.relative_key == basis
    else:
        assert basis.frame == 0 and detail.frame == 12.5 and basis.interpolation == detail.interpolation == "KEY_LINEAR"

    active_scene.cursor.location[axis] = cursor
    stored = _stored_points(obj, basis, detail)
    shifted = stored - np.array(tuple(active_scene.cursor.location))
    assert np.array_equal(shifted, shifted.astype(np.float32))
    assert stored[2, 0, axis] - stored[1, 0, axis] == displacement != 0
    # An actual old pose moves. At the candidate origin the same sample either
    # survives or rounds back to Basis despite the exact stored key endpoints.
    weights = (0, *INTERIOR, 1) if keep else (0, witness)
    old_poses = {weight: _key_pose(obj, detail, weight) for weight in weights}
    group_factor = 1 if group_weight is None else group_weight
    assert old_poses[0][0, axis] == 0
    assert old_poses[witness][0, axis] == witness * displacement * group_factor != 0
    start, end, amount = map(np.float32, (shifted[1, 0, axis], shifted[2, 0, axis], witness))
    if relative:
        candidate = start + (amount * np.float32(group_factor)) * (end - start)
    else:
        candidate = (np.float32(1) - amount) * start + amount * end
    assert (candidate != start) == keep
    _key_pose(obj, detail, current)
    assert not obj.matrix_world.translation.length_squared

    moved, denied = False, False
    try:
        moved = call(bpy.ops.angelo.place_origin, where="CURSOR", objects=names(obj))
    except RuntimeError as error:
        if "would lose mesh or shape-key detail" not in str(error):
            raise
        denied = True
    if keep:
        poses = {weight: _key_pose(obj, detail, weight) for weight in weights}
        check(label, moved and obj.location == active_scene.cursor.location
              and all(np.allclose(pose, old_poses[weight], rtol=0, atol=TOL)
                      and np.sign(pose[0, axis] - poses[0][0, axis]) == np.sign(old_poses[weight][0, axis])
                      for weight, pose in poses.items()))
    else:
        check(label, denied and not obj.location.length_squared
              and np.array_equal(stored, _stored_points(obj, basis, detail)))


def origin_sampled_motion():
    _origin_case("relative_partial_pose_refuses", True, 0, -(2 ** 18), 2 ** -5, False)
    _origin_case("absolute_partial_pose_refuses", False, 0, -(2 ** 18), 2 ** -5, False)
    _origin_case("relative_safe_offset_keeps_motion", True, 1, 2 ** 12, -(2 ** -4), True)
    _origin_case("absolute_safe_offset_keeps_motion", False, 2, -(2 ** 13), 2 ** -4, True)
    _origin_case("relative_slider_minimum_is_checked", True, 0, -(2 ** 17), 0.25, False,
                 witness=-(2 ** -7), limits=(-(2 ** -7), 1))
    _origin_case("relative_slider_maximum_is_checked", True, 0, -(2 ** 17), 0.25, False,
                 witness=2 ** -7, limits=(-1, 2 ** -7))
    # The wide triangle also admits this small drift in the current-geometry tolerance.
    _origin_case("relative_current_pose_is_checked", True, 0, -(2 ** 17), 0.25, False,
                 witness=2 ** -6, current=2 ** -6, span=4096)
    _origin_case("relative_group_weight_is_applied", True, 0, -(2 ** 17), 0.25, False,
                 witness=0.125, group_weight=0.125)


BOX_CORNERS = tuple((x, y, z) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1))
BOX_FACES = ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5))


def _box_support(boxes, prop_center, containing_shells):
    scene = fresh()
    points, faces = [], []
    for index, (center, size) in enumerate(boxes):
        points.extend(tuple(c + s * d for c, s, d in zip(center, size, corner)) for corner in BOX_CORNERS)
        faces.extend(tuple(8 * index + vertex for vertex in face)[::(-1 if index % 2 else 1)] for face in BOX_FACES)
    support = mesh_object("Joined unwelded boxes", points, faces)
    prop = add("cube", "Contained prop", prop_center, scale=(0.125, 0.125, 0.125))
    select([prop])
    bpy.context.view_layer.update()
    actual, triangles = world(support)
    assert len(scene.objects) == 2 and support.visible_get() and prop.visible_get() and bpy.context.mode == "OBJECT"
    assert len(actual) == 8 * len(boxes) and len(triangles) == 12 * len(boxes)
    assert np.array_equal(np.asarray(points), np.array([tuple(point) for point in actual]))
    assert sum(len(shell) == 12 for shell in helpers_set_down._closed_components(np.asarray(triangles))) == len(boxes)
    centers, radii = np.asarray(boxes).transpose(1, 0, 2)
    low, high = centers - radii, centers + radii
    prop_low, prop_high = np.asarray(prop_center) - 0.125, np.asarray(prop_center) + 0.125
    contains = ((low < prop_low) & (prop_high < high)).all(axis=1)
    overlaps = ((low < prop_high) & (prop_low < high)).all(axis=1)
    assert np.array_equal(contains, overlaps) and np.count_nonzero(contains) == containing_shells
    prop_points = np.array([tuple(point) for point in world(prop)[0]])
    assert np.array_equal(prop_points.min(axis=0), prop_low) and np.array_equal(prop_points.max(axis=0), prop_high)
    assert prop_low[2] > 0
    return prop


def overlapping_shell_chains():
    boxes = [((x, 0, 10), (half, half, half)) for x, half in ((0, 10), (2, 6), (3, 4), (4, 1), (10, 8), (7.5, 5))]
    prop = _box_support(boxes, (4, 0.125, 10), len(boxes))
    # The innermost shell is odd along one chain and even along another. Its
    # top at 11 still lies in the first solid's island. The first gap starts at 14.
    check("shared_shell_keeps_the_solid_chain", call(bpy.ops.angelo.set_down, objects=names(prop), support="SURFACE")
          and abs(low_z(prop) - 14) < TOL)

    boxes = [((-1, 0, 7), (4, 3, 4)), ((2, 1, 8), (4, 3.5, 4)), ((0.75, 0, 8), (1, 1.25, 1.5))]
    prop = _box_support(boxes, (0.625, 0.125, 8), len(boxes))
    check("overlapping_solids_share_a_cavity", call(bpy.ops.angelo.set_down, objects=names(prop), support="SURFACE")
          and abs(low_z(prop) - 6.5) < TOL)


def _count_shell_work(prop, work, limits):
    shell, volume = helpers_set_down._Shell, helpers_set_down._Volume
    original_query = volume.inside
    marker = "Set Down exceeded fixture shell work limit"

    def count_query(owner, point):
        work["queries"] += 1
        return original_query(owner, point)

    def counted(method, field):
        def count(owner, arg):
            work[field] += 1
            if field == "enclosure_tests" and not work["queries"]:
                work["enclosures_before_query"] += 1
            # Stop a restored eager all-pairs pass before it can stall the suite.
            if work[field] > limits[field]:
                raise RuntimeError(marker)
            return method(owner, arg)
        return count

    try:
        with (patch.object(volume, "inside", count_query),
              patch.object(shell, "inside", counted(shell.inside, "point_tests")),
              patch.object(shell, "encloses", counted(shell.encloses, "enclosure_tests"))):
            return call(bpy.ops.angelo.set_down, objects=names(prop), support="SURFACE")
    except RuntimeError as error:
        if marker not in str(error):
            raise
        return False


def indexed_shell_work():
    count = 3001  # Odd nesting parity puts the prop in material at the innermost shell.
    center = (0, 0, 4096)
    concentric = [(center, (half, half, half)) for half in range(1, count + 1)]
    disjoint = [((5, 4 * index, 3 + index % 11), (1, 1, 1)) for index in range(4096)]
    other_center = disjoint[len(disjoint) // 2][0]
    for label, boxes, start, containing, limits in (
            ("concentric", concentric, (0.25, -0.125, center[2]), count,
             {"point_tests": 16 * count, "enclosure_tests": 2 * count}),
            ("disjoint", disjoint, other_center, 1, {"point_tests": 16, "enclosure_tests": 0})):
        prop = _box_support(boxes, start, containing)
        work = {"shells": len(boxes), "shells_containing_prop": containing, "queries": 0,
                "point_tests": 0, "enclosure_tests": 0, "enclosures_before_query": 0}
        REPORT["shell_work"][label] = work
        moved = _count_shell_work(prop, work, limits)
        check(label + "_shells_settle", moved and abs(low_z(prop) - (start[2] + 1)) < TOL)
        check(label + "_shell_query_work", work["queries"] > 0 and not work["enclosures_before_query"]
              and 0 < work["point_tests"] <= limits["point_tests"]
              and (count - 1 if label == "concentric" else 0) <= work["enclosure_tests"] <= limits["enclosure_tests"])


def main():
    try:
        for phase in (weld_at_scaled_cutoffs, weld_rank, origin_sampled_motion, overlapping_shell_chains,
                      indexed_shell_work):
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["success"] = all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-r5.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
