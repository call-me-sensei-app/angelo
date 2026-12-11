# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mesh/shape-key local extent bounds, Armature FK boxes and Mirror boxes for Flesh."""

import math

from .refusal_codes import RefusalError
from .flesh_bounds_math import (
    EMPTY, MAX_PARENT_DEPTH, _box_pad, _box_union, _finite_number, _finite_vec3,
    _has_animation, _mat3_vec, _mat4_identity, _mat4_inv, _mat4_mul, _mat4_point,
    _mat4_rows, _transform_box, world_matrix,
)

def _points_coords(points):
    """Return Nx3 float64 coordinates (numpy when available on real Blender buffers, else pure Python), or None."""
    if hasattr(points, "foreach_get"):
        import numpy
        values = numpy.empty(len(points) * 3, dtype=numpy.float32)
        points.foreach_get("co", values)
        return values.reshape(-1, 3).astype(numpy.float64)
    out = []
    for p in points:
        co = getattr(p, "co", None)
        if co is None:
            return None
        out.append((float(co[0]), float(co[1]), float(co[2])))
    return out


def _box_of_coords(coords):
    if coords is None:
        return None
    if len(coords) == 0:
        return EMPTY
    if hasattr(coords, "min") and hasattr(coords, "max"):
        import numpy
        if not numpy.isfinite(coords).all():
            return None
        return (tuple(float(v) for v in coords.min(axis=0)), tuple(float(v) for v in coords.max(axis=0)))
    xs = [p[0] for p in coords]
    ys = [p[1] for p in coords]
    zs = [p[2] for p in coords]
    if not (all(math.isfinite(v) for v in xs) and all(math.isfinite(v) for v in ys)
            and all(math.isfinite(v) for v in zs)):
        return None
    return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def _vertex_group_weights(obj, name, count):
    """Match Blender's ``get_weights_array`` (key.cc:791) without requiring numpy at module load."""
    if not name:
        return "full", None
    groups = getattr(obj, "vertex_groups", None)
    if groups is None:
        return "hull", None
    group = (groups.get(name) if hasattr(groups, "get")
             else next((item for item in groups if getattr(item, "name", None) == name), None))
    if group is None:
        return "full", None
    group_index = group.index
    weights = [0.0] * count
    has_any = False
    for index, vertex in enumerate(obj.data.vertices):
        for item in getattr(vertex, "groups", ()):
            has_any = True
            if item.group == group_index:
                weights[index] = float(item.weight)
                break
    return ("weights", weights) if has_any else ("uniform_0_or_1", None)


def _blend_coords(base, target, weights=None, scale=1.0):
    if hasattr(base, "shape"):
        import numpy
        delta = (target - base) * scale
        if weights is not None:
            w = numpy.asarray(weights, dtype=numpy.float64).reshape(-1, 1)
            delta = w * delta
        return base + delta
    out = []
    for idx, (b, t) in enumerate(zip(base, target)):
        w = scale if weights is None else scale * weights[idx]
        out.append((b[0] + w * (t[0] - b[0]), b[1] + w * (t[1] - b[1]), b[2] + w * (t[2] - b[2])))
    return out


def local_mesh_extents(obj, *, strict_keys=False):
    """``(box, exact)`` of ``obj.data`` after shape keys, in local space.

    ``box`` is ``(low, high)``, ``EMPTY`` (0 vertices), or ``None`` (unbounded / non-finite).
    ``exact`` is True iff ``box`` matches the exact per-axis bounds Blender feeds to the first modifier
    (required by Array ``FIT_LENGTH``/``FIT_CURVE`` with relative offset, where span is in the denominator).
    When ``strict_keys`` is True, curved absolute shape keys raise ``RefusalError`` (Voxel Remesh contract).
    """
    mesh = getattr(obj, "data", None)
    if mesh is None or _has_animation(mesh):
        return None, False
    count = len(mesh.vertices)
    if not count:
        return EMPTY, True
    key = getattr(mesh, "shape_keys", None)
    if key is not None and _has_animation(key):
        return None, False
    blocks = list(getattr(key, "key_blocks", None) or ()) if key is not None else []
    if not blocks:
        box = _box_of_coords(_points_coords(mesh.vertices))
        return box, box not in (None, EMPTY)
    if getattr(obj, "show_only_shape_key", False):
        locked = getattr(obj, "active_shape_key", None)
        locked = key.reference_key if (locked is None or locked.mute) else locked
        points = _points_coords(locked.data)
        if points is None:
            return None, False
        if getattr(locked, "vertex_group", "") and locked != key.reference_key:
            kind, weights = _vertex_group_weights(obj, locked.vertex_group, count)
            if kind == "full":
                box = _box_of_coords(points)
                return box, box not in (None, EMPTY)
            base = _points_coords(key.reference_key.data)
            if base is None:
                return None, False
            if kind == "weights" and len(weights) == len(points):
                box = _box_of_coords(_blend_coords(base, points, weights))
                return box, box not in (None, EMPTY)
            b_base = _box_of_coords(base)
            b_pts = _box_of_coords(points)
            if b_base is None or b_pts is None:
                return None, False
            if kind == "uniform_0_or_1":
                # Could evaluate to either base (dvert empty -> 0) or points (dvert null -> 1): union covers both!
                return _box_union(b_base, b_pts), False
            return _box_union(b_base, b_pts), False
        box = _box_of_coords(points)
        return box, box not in (None, EMPTY)
    if not key.use_relative:
        if any(block.interpolation != "KEY_LINEAR" for block in blocks):
            if strict_keys:
                raise RefusalError("FLESH collider %r: a Voxel Remesh over absolute shape keys with curved "
                                   "interpolation is not supported in this version" % obj.name[:64], code="UNSUPPORTED")
            return None, False
        union = _box_of_coords(_points_coords(blocks[0].data))
        for block in blocks[1:]:
            union = _box_union(union, _box_of_coords(_points_coords(block.data)))
        return union, False
    # Relative shape keys:
    reference = key.reference_key
    base = _points_coords(reference.data)
    if base is None:
        return None, False
    use_np = hasattr(base, "shape")
    if use_np:
        import numpy
        low_pts, high_pts = base.copy(), base.copy()
    else:
        low_pts, high_pts = [list(p) for p in base], [list(p) for p in base]
    exact = True
    uniform_terms = []
    weight_cache = {}
    for block in blocks:
        if block == reference or block.mute or not block.value or block.relative_key is None:
            continue
        pts = _points_coords(block.data)
        rel = _points_coords(block.relative_key.data)
        if pts is None or rel is None:
            return None, False
        vg_name = getattr(block, "vertex_group", "")
        if vg_name not in weight_cache:
            weight_cache[vg_name] = _vertex_group_weights(obj, vg_name, count)
        kind, weights = weight_cache[vg_name]
        if use_np:
            term = float(block.value) * (pts - rel)
            if kind == "full" or (kind == "weights" and len(weights) == len(term)):
                delta = term if kind == "full" else numpy.asarray(weights, dtype=numpy.float64).reshape(-1, 1) * term
                low_pts = low_pts + delta
                high_pts = high_pts + delta
            elif kind == "uniform_0_or_1":
                exact = False
                uniform_terms.append(term)
            else:
                exact = False
                low_pts = low_pts + numpy.minimum(term, 0.0)
                high_pts = high_pts + numpy.maximum(term, 0.0)
        else:
            val = float(block.value)
            term = [(val * (p[0] - r[0]), val * (p[1] - r[1]), val * (p[2] - r[2])) for p, r in zip(pts, rel)]
            if kind == "full" or (kind == "weights" and len(weights) == len(term)):
                for idx, d in enumerate(term):
                    w = 1.0 if kind == "full" else weights[idx]
                    for a in range(3):
                        low_pts[idx][a] += w * d[a]
                        high_pts[idx][a] += w * d[a]
            elif kind == "uniform_0_or_1":
                exact = False
                uniform_terms.append(term)
            else:
                exact = False
                for idx, d in enumerate(term):
                    for a in range(3):
                        low_pts[idx][a] += min(d[a], 0.0)
                        high_pts[idx][a] += max(d[a], 0.0)
    b_zero = _box_union(_box_of_coords(low_pts), _box_of_coords(high_pts))
    if b_zero is None:
        return None, False
    if uniform_terms:
        if use_np:
            delta = sum(uniform_terms)
            b_one = _box_union(_box_of_coords(low_pts + delta), _box_of_coords(high_pts + delta))
        else:
            delta = [(sum(t[i][0] for t in uniform_terms), sum(t[i][1] for t in uniform_terms),
                      sum(t[i][2] for t in uniform_terms)) for i in range(count)]
            shifted_lo = [(p[0] + d[0], p[1] + d[1], p[2] + d[2]) for p, d in zip(low_pts, delta)]
            shifted_hi = [(p[0] + d[0], p[1] + d[1], p[2] + d[2]) for p, d in zip(high_pts, delta)]
            b_one = _box_union(_box_of_coords(shifted_lo), _box_of_coords(shifted_hi))
        return _box_union(b_zero, b_one), False
    return b_zero, exact


def _armature_fk_matrices(arm_obj):
    """Exact pose-bone deform matrices in armature space for LBS, or None if not statically provable."""
    if arm_obj is None or getattr(arm_obj, "type", None) != "ARMATURE":
        return None
    data = getattr(arm_obj, "data", None)
    pose = getattr(arm_obj, "pose", None)
    if data is None or pose is None:
        return None
    if _has_animation(arm_obj) or _has_animation(data):
        return None
    if len(getattr(arm_obj, "constraints", ()) or ()) > 0:
        return None
    bones = list(getattr(data, "bones", ()) or ())
    if not bones:
        return []
    if getattr(data, "pose_position", "POSE") == "REST":
        return [_mat4_identity()]
    pose_bones = getattr(pose, "bones", None)
    if pose_bones is None:
        return None
    # Scan all pose bones regardless of use_deform: IK / SPLINE_IK on a non-deform tip/helper
    # bone bends ancestor deform bones whose own matrix_basis remains identity.
    all_pchans = pose_bones.values() if hasattr(pose_bones, "values") else pose_bones
    for pchan in all_pchans:
        for con in getattr(pchan, "constraints", ()) or ():
            if getattr(con, "type", "") in ("IK", "SPLINE_IK"):
                inf = getattr(con, "influence", 1.0)
                active = (getattr(con, "enabled", True)
                          and not getattr(con, "mute", False)
                          and (not _finite_number(inf) or float(inf) != 0.0))
                if active:
                    return None
    pose_cache = {}
    visiting = set()

    def pose_mat(bone):
        name = bone.name
        if name in pose_cache:
            return pose_cache[name]
        if name in visiting or len(visiting) >= MAX_PARENT_DEPTH:
            return None
        visiting.add(name)
        pchan = pose_bones.get(name) if hasattr(pose_bones, "get") else None
        if pchan is None:
            return None
        if len(getattr(pchan, "constraints", ()) or ()) > 0:
            return None
        if getattr(bone, "bbone_segments", 1) > 1:
            return None
        if not getattr(bone, "use_inherit_rotation", True):
            return None
        if getattr(bone, "inherit_scale", "FULL") != "FULL":
            return None
        if not getattr(bone, "use_local_location", True):
            return None
        if getattr(bone, "use_connect", False):
            ploc = getattr(pchan, "location", (0.0, 0.0, 0.0))
            if any(abs(float(v)) > 0.0 for v in ploc):
                return None
        rest = _mat4_rows(bone.matrix_local)
        basis = _mat4_rows(pchan.matrix_basis)
        if rest is None or basis is None:
            return None
        if bone.parent is None:
            result = _mat4_mul(rest, basis)
        else:
            parent_pose = pose_mat(bone.parent)
            parent_rest = _mat4_rows(bone.parent.matrix_local)
            parent_rest_inv = _mat4_inv(parent_rest) if parent_rest is not None else None
            if parent_pose is None or parent_rest_inv is None:
                return None
            rest_local = _mat4_mul(parent_rest_inv, rest)
            result = _mat4_mul(_mat4_mul(parent_pose, rest_local), basis)
        visiting.remove(name)
        pose_cache[name] = result
        return result

    deform_mats = []
    for bone in bones:
        if not getattr(bone, "use_deform", True):
            continue
        p_mat = pose_mat(bone)
        rest = _mat4_rows(bone.matrix_local)
        rest_inv = _mat4_inv(rest) if rest is not None else None
        if p_mat is None or rest_inv is None:
            return None
        deform_mats.append(_mat4_mul(p_mat, rest_inv))
    return deform_mats


def _armature_box(obj, modifier, box, obj_world):
    """Conservative AABB after an LBS Armature modifier (convex combination of deform bones + identity)."""
    if box in (None, EMPTY):
        return box
    if (getattr(modifier, "use_deform_preserve_volume", False)
            or getattr(modifier, "use_multi_modifier", False)
            or getattr(modifier, "use_bone_envelopes", False)):
        return None
    arm_obj = getattr(modifier, "object", None)
    if arm_obj is None:
        return box
    deform_arm = _armature_fk_matrices(arm_obj)
    if deform_arm is None:
        return None
    if not deform_arm:
        return box
    arm_world = world_matrix(arm_obj)
    if obj_world is None or arm_world is None:
        return None
    obj_inv = _mat4_inv(obj_world)
    arm_inv = _mat4_inv(arm_world)
    if obj_inv is None or arm_inv is None:
        return None
    arm_to_obj = _mat4_mul(obj_inv, arm_world)
    obj_to_arm = _mat4_mul(arm_inv, obj_world)
    union = box  # Unweighted vertices keep identity transform.
    for mat in deform_arm:
        in_obj = _mat4_mul(_mat4_mul(arm_to_obj, mat), obj_to_arm)
        transformed = _transform_box(in_obj, box)
        if transformed is None:
            return None
        union = _box_union(union, transformed)
    return union


def _mirror_box(obj, modifier, box, exact, obj_world):
    """Propagate local AABB across a Mirror modifier (local origin or static ``mirror_object``)."""
    if box in (None, EMPTY):
        return box, exact
    axes = tuple(bool(v) for v in getattr(modifier, "use_axis", (True, False, False)))
    if not any(axes):
        return box, exact
    bisect = tuple(bool(v) for v in getattr(modifier, "use_bisect_axis", (False, False, False)))
    origin = getattr(modifier, "mirror_object", None)
    if origin is None:
        low, high = list(box[0]), list(box[1])
        for axis in range(3):
            if axes[axis]:
                lo_a, hi_a = low[axis], high[axis]
                low[axis] = min(lo_a, -hi_a)
                high[axis] = max(hi_a, -lo_a)
        # Without bisect, every original vertex is kept and mirrored unless merge moves an extremum.
        # Local mirror merge only averages p with its mirror across axis `a` when 2 * |p[a]| < merge_threshold,
        # leaving unmirrored coordinates unchanged. An extremum M_a = high[a] can move iff 2 * M_a <= merge_threshold.
        use_merge = bool(getattr(modifier, "use_mirror_merge", False))
        merge_tol = getattr(modifier, "merge_threshold", 0.001)
        merge_breaks_exact = False
        if use_merge:
            if not _finite_number(merge_tol) or float(merge_tol) < 0.0 or float(merge_tol) >= 1e18:
                merge_breaks_exact = True
            elif float(merge_tol) > 0.0:
                tol = float(merge_tol)
                max_coord = max(abs(v) for v in (*low, *high))
                if max_coord >= 1e37 or any(
                    axes[a] and 2.0 * high[a] <= tol * (1.0 + 1e-4) + 1e-6 for a in range(3)
                ):
                    merge_breaks_exact = True
        return (tuple(low), tuple(high)), (
            exact and not any(a and b for a, b in zip(axes, bisect)) and not merge_breaks_exact
        )
    # Mirror around another object: transform into origin's local space, mirror active axes, transform back.
    if obj_world is None:
        obj_world = world_matrix(obj)
    origin_world = world_matrix(origin)
    if obj_world is None or origin_world is None:
        return None, False
    origin_inv = _mat4_inv(origin_world)
    obj_inv = _mat4_inv(obj_world)
    if origin_inv is None or obj_inv is None:
        return None, False
    to_origin = _mat4_mul(origin_inv, obj_world)
    from_origin = _mat4_mul(obj_inv, origin_world)
    in_origin = _transform_box(to_origin, box, pad=False)
    if in_origin is None:
        return None, False
    m_lo, m_hi = list(in_origin[0]), list(in_origin[1])
    for axis in range(3):
        if axes[axis]:
            lo_a, hi_a = m_lo[axis], m_hi[axis]
            m_lo[axis] = min(lo_a, -hi_a)
            m_hi[axis] = max(hi_a, -lo_a)
    back = _transform_box(from_origin, (tuple(m_lo), tuple(m_hi)), pad=True)
    if back is None:
        return None, False
    return _box_union(box, back), False


