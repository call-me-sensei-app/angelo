# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sample Blender's float32 shape-key evaluation in both origin frames."""

import bmesh
import numpy as np

INTERIOR = tuple(i / 8 for i in range(1, 8))
ROUNDOFF = 2.0 ** -24   # float32 unit roundoff
# The share of a vertex's own motion in a key that a move may lose to float32 rounding: the animation keeps its shape
# to a thousandth of how far that vertex moves. Rounding loss is always below the new location's float32 resolution;
# whether that matters depends on the motion it is part of (a micron of a metre-long move at 18 m is invisible, a
# 2^-7 m step of a quarter-metre move at 2^18 m is not).
SHAPE = 1 / 1024


def _preserves_motion(before, after, old_start, new_start, noise=0.0, reach=0.0):
    """Whether motion the old frame shows survives the move. ``noise`` bounds the old frame's own float32 evaluation
    error: a difference within it is rounding, not authored motion (an exact Catmull-Rom midpoint that rounds one ulp
    off its start; review r7 MUST 2). ``reach`` is how far the vertex moves in the key: a difference within ``SHAPE``
    of it may round away. Motion clear of both that the new frame loses or reverses is refused."""
    floor = np.maximum(noise, SHAPE * reach)
    moved = np.isfinite(before) & np.isfinite(old_start) & (np.abs(before - old_start) > floor)
    same_direction = (((before > old_start) & (after > new_start)) |
                      ((before < old_start) & (after < new_start)))
    return (~moved | (np.isfinite(after) & np.isfinite(new_start) & same_direction)).all()


_WEIGHT_RECORD = np.dtype([("vertex", "=i4"), ("group", "=i4"), ("weight", "=f4")])


def _group_weights(obj, coordinates):
    groups = {group.name: group.index for group in obj.vertex_groups}
    used = {key.vertex_group for key in coordinates} & groups.keys()
    if not used:
        return {}
    # Read deform weights straight from C when any weight is stored, avoiding a temporary BMesh copy of every shape key
    # (prior SHOULD 2: ~150 MB on a 250k-vertex, 50-key mesh). Fall back to BMesh only when empty/unavailable so an
    # absent deform layer (unmasked in key.cc) stays distinct from an allocated all-zero layer.
    raw = getattr(obj.data, "angelo_vertex_group_weights", None)
    if isinstance(raw, (bytes, bytearray)) and raw and len(raw) % _WEIGHT_RECORD.itemsize == 0:
        records = np.frombuffer(raw, dtype=_WEIGHT_RECORD)
        count = len(obj.data.vertices)
        result = {}
        for name in used:
            values = np.zeros(count, dtype=np.float32)
            hit = records["group"] == groups[name]
            if hit.any():
                # Assign in reverse so the first stored entry per vertex wins, matching BKE_defvert_find_weight.
                values[records["vertex"][hit][::-1]] = records["weight"][hit][::-1]
            result[name] = values
        return result
    # MeshVertex.groups can create the deform layer when read. A detached BMesh
    # distinguishes an absent layer (unmasked in key.cc) from zero weights.
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data, face_normals=False, vertex_normals=False)
        deform = bm.verts.layers.deform.active
        if deform is None:
            return {}
        return {name: np.fromiter((vert[deform].get(groups[name], 0.0) for vert in bm.verts),
                                  dtype=np.float32, count=len(bm.verts)) for name in used}
    finally:
        bm.free()


def preserves_relative_motion(obj, basis, coordinates):
    old_basis, new_basis = coordinates[basis]
    masks = _group_weights(obj, coordinates)
    for key, (old, new) in coordinates.items():
        reference = key.relative_key
        if key == basis or reference is None or reference == key:
            continue
        old_ref, new_ref = coordinates[reference]
        moving = old != old_ref
        group = masks.get(key.vertex_group)
        if group is not None:
            moving &= group[:, None] != 0
        if not moving.any():
            continue
        old_start, new_start = old_basis[moving], new_basis[moving]
        old_delta, new_delta = old[moving] - old_ref[moving], new[moving] - new_ref[moving]
        factor = np.float32(1) if group is None else group[np.nonzero(moving)[0]]
        low, high = key.slider_min, key.slider_max
        # How far the slider takes each vertex (its whole move, every axis), for each moving component: a tiny axis
        # of a large move may round away (review r8 MUST 2: 0.5 um of Z beside 61 um of X refused a move).
        span = np.linalg.norm((old - old_ref).astype(np.float64), axis=1)
        if group is not None:
            span = span * np.abs(group)
        reach = np.broadcast_to(span[:, None], old.shape)[moving] * max(abs(low), abs(high))
        samples = {key.value, low, high, *(low + t * (high - low) for t in INTERIOR),
                   *(t for t in INTERIOR if low < t < high)}
        # key_evaluate_relative_float3 starts from Basis even when the delta is
        # relative to another key. A vertex-group weight multiplies the slider first.
        for value in map(np.float32, samples - {0}):
            weight = value * factor
            # Rounding of the delta, the product and the sum: a few ulps of the operands' magnitude.
            noise = 4 * ROUNDOFF * (np.abs(old_start) + np.abs(weight * old_delta))
            if not _preserves_motion(old_start + weight * old_delta, new_start + weight * new_delta,
                                     old_start, new_start, noise, reach):
                return False
    return True


def _curve_weights(interpolation, t):
    # key_curve_position_weights in key.cc. Float32 scalars keep the same rounding at every operation.
    one, two, three, half = map(np.float32, (1, 2, 3, 0.5))
    if interpolation == "KEY_LINEAR":
        return np.array((0, one - t, t, 0), dtype=np.float32)
    t2 = t * t
    t3 = t2 * t
    if interpolation == "KEY_BSPLINE":
        sixth, two_thirds = map(np.float32, (0.16666666, 0.66666666))
        return np.array((-sixth * t3 + half * t2 - half * t + sixth,
                         half * t3 - t2 + two_thirds,
                         -half * t3 + half * t2 + half * t + sixth,
                         sixth * t3), dtype=np.float32)
    curvature = np.float32(0.71) if interpolation == "KEY_CARDINAL" else half
    return np.array((-curvature * t3 + two * curvature * t2 - curvature * t,
                     (two - curvature) * t3 + (curvature - three) * t2 + one,
                     (curvature - two) * t3 + (three - two * curvature) * t2 + curvature * t,
                     curvature * t3 - curvature * t2), dtype=np.float32)


def _absolute_pose(points, left, right, t):
    weights = _curve_weights(left, t)
    if right != left:
        weights = (np.float32(1) - t) * weights + t * _curve_weights(right, t)
    # flerp in key.cc blends the coordinates themselves in this order.
    a, b, c, d = (weight * point for weight, point in zip(weights, points))
    return a + b + c + d


def _absolute_noise(points, left, right, t):
    """A bound on the float32 error of ``_absolute_pose``: the weights' own rounding (each a short polynomial in t, or a
    blend of two), the four products and the three sums, as a multiple of the unit roundoff times sum |w_i * p_i|."""
    weights = _curve_weights(left, t).astype(np.float64)
    if right != left:
        weights = (1 - float(t)) * weights + float(t) * _curve_weights(right, t).astype(np.float64)
    magnitude = sum(abs(weight) * np.abs(point.astype(np.float64)) for weight, point in zip(weights, points))
    return 16 * ROUNDOFF * magnitude


def preserves_absolute_motion(time, ordered, coordinates):
    scale = np.float32(100)
    current = np.float32(time) / scale
    frames = np.array([key.frame for key in ordered], dtype=np.float32) / scale
    for index, (left, right) in enumerate(zip(ordered, ordered[1:])):
        first, last = frames[index:index + 2]
        if last <= first:
            continue
        controls = (ordered[max(index - 1, 0)], left, right, ordered[min(index + 2, len(ordered) - 1)])
        before, after = zip(*(coordinates[key] for key in controls))
        linear_segment = left.interpolation == "KEY_LINEAR" and right.interpolation == "KEY_LINEAR"
        moving = before[1] != before[2]
        if not linear_segment:
            moving |= (before[0] != before[1]) | (before[3] != before[1])
        if not moving.any():
            continue
        # Active controls' spread per vertex (its whole move, every axis), for each moving component.
        # On a linear segment neighbouring keys have zero weight and never widen its allowance.
        active_before = before[1:3] if linear_segment else before
        spread = np.max([np.linalg.norm((points - before[1]).astype(np.float64), axis=1) for points in active_before],
                        axis=0)
        reach = np.broadcast_to(spread[:, None], moving.shape)[moving]
        before = tuple(points[moving] for points in before)
        after = tuple(points[moving] for points in after)
        left_type, right_type = left.interpolation, right.interpolation
        old_start, new_start, start_noise = before[1], after[1], 0.0
        samples = INTERIOR
        if "KEY_BSPLINE" in (left_type, right_type):
            old_start = _absolute_pose(before, left_type, right_type, np.float32(0))
            new_start = _absolute_pose(after, left_type, right_type, np.float32(0))
            start_noise = _absolute_noise(before, left_type, right_type, np.float32(0))
            samples += (1.0,)
        if first < current < last:
            samples += ((current - first) / (last - first),)
        for fraction in map(np.float32, samples):
            noise = start_noise + _absolute_noise(before, left_type, right_type, fraction)
            if not _preserves_motion(_absolute_pose(before, left_type, right_type, fraction),
                                     _absolute_pose(after, left_type, right_type, fraction), old_start, new_start,
                                     noise, reach):
                return False
    return True
