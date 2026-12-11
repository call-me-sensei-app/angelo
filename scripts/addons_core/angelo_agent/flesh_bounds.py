# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Static local/body-space AABB bounds, extent propagation and Array fit bounds for Flesh.

Pure Python (no top-level ``bpy`` or ``numpy``). Every bound is provably conservative against
``MOD_flesh.cc`` and ``MOD_array.cc``; anything whose extents or transforms cannot be proven
before evaluation fails closed (returns ``None``).
"""

import math

from .refusal_codes import RefusalError
from .flesh_bounds_math import (
    ARRAY_MIN_OFFSET, EMPTY, EXIT_REACH, MAX_COLLIDER_ARRAY_COUNT, MAX_PARENT_DEPTH, MAX_PUSH,
    RING_P0, RING_P1, SURFACE_GAP, THICKNESS_MAX_RATIO, _EXACT_BOX_MODIFIERS, _HULL_BOX_MODIFIERS,
    _SQRT1_3, _TOPOLOGY_PRESERVING, _box_diag, _box_grow, _box_pad, _box_union, _boxes_overlap,
    _finite_number, _finite_vec3, _has_animation, _is_identity_deltas, _local_basis_matrix,
    _mat3_inv, _mat3_vec, _mat4_identity, _mat4_inv, _mat4_mul, _mat4_point, _mat4_rows,
    _nurbs_point_weight, _transform_box, _vec3_len, collider_to_body, invertible_basis, mat4_to_scale, world_matrix,
)
from .flesh_bounds_extents import (
    _armature_box, _armature_fk_matrices, _blend_coords, _box_of_coords, _mirror_box,
    _points_coords, _vertex_group_weights, local_mesh_extents,
)
from .flesh_bounds_modifiers import (
    _array_box, _virtual_deform, array_count_bound, curve_path_length_bound, propagate_modifier_box,
)

def plain_curve_or_surface_local_box(obj):
    """Conservative local AABB for a modifier-free NURBS Surface or plain (unbeveled) Curve, else None."""
    if len(getattr(obj, "modifiers", ()) or ()) > 0 or _virtual_deform(obj):
        return None
    data = getattr(obj, "data", None)
    if data is None or getattr(data, "shape_keys", None) is not None or _has_animation(data):
        return None
    if obj.type == "CURVE":
        if (getattr(data, "bevel_depth", 0.0) != 0.0 or getattr(data, "extrude", 0.0) != 0.0
                or getattr(data, "offset", 0.0) != 0.0
                or getattr(data, "bevel_object", None) is not None
                or getattr(data, "taper_object", None) is not None
                or getattr(data, "bevel_mode", "ROUND") == "PROFILE"):
            return None
    splines = list(getattr(data, "splines", ()) or ())
    if not splines:
        return EMPTY
    lo = [math.inf, math.inf, math.inf]
    hi = [-math.inf, -math.inf, -math.inf]
    any_pt = False

    def include(vec):
        nonlocal any_pt
        p = _finite_vec3(vec)
        if p is None:
            return False
        any_pt = True
        for a in range(3):
            if p[a] < lo[a]:
                lo[a] = p[a]
            if p[a] > hi[a]:
                hi[a] = p[a]
        return True

    for spline in splines:
        kind = getattr(spline, "type", "")
        if kind == "BEZIER":
            for bp in getattr(spline, "bezier_points", ()) or ():
                if not (include(bp.co) and include(bp.handle_left) and include(bp.handle_right)):
                    return None
        elif kind in ("POLY", "NURBS"):
            for pt in getattr(spline, "points", ()) or ():
                if kind == "NURBS" and _nurbs_point_weight(pt) is None:
                    return None
                if not include(pt.co):
                    return None
        else:
            return None
    return (tuple(lo), tuple(hi)) if any_pt else EMPTY


def collider_body_space_box(body_world, collider):
    """Proven AABB of ``collider`` in ``body``'s local space (union of viewport & render stacks), or None/EMPTY."""
    col_world = world_matrix(collider)
    if col_world is None:
        return None
    to_body = collider_to_body(body_world, col_world)
    if to_body is None:
        return None
    kind = getattr(collider, "type", "")
    if kind in ("CURVE", "SURFACE"):
        local_box = plain_curve_or_surface_local_box(collider)
        if local_box in (None, EMPTY):
            return local_box
        return _transform_box(to_body, local_box)
    if kind != "MESH":
        return None
    if _virtual_deform(collider):
        return None
    base_box, base_exact = local_mesh_extents(collider, strict_keys=False)
    if base_box is None:
        return None
    if base_box == EMPTY:
        return EMPTY
    modifiers = list(getattr(collider, "modifiers", ()) or ())
    if not modifiers:
        if len(getattr(collider.data, "polygons", ())) == 0:
            return EMPTY  # MOD_flesh.cc:1031 skips colliders with faces_num == 0.
        return _transform_box(to_body, base_box)
    union_local = EMPTY
    for visible in ("show_viewport", "show_render"):
        box, exact = base_box, base_exact
        for mod in modifiers:
            if not getattr(mod, visible, True):
                continue
            box, exact = propagate_modifier_box(collider, mod, box, exact, obj_world=col_world, allow_armature=False)
            if box is None:
                return None
        union_local = _box_union(union_local, box)
    if union_local in (None, EMPTY):
        return union_local
    return _transform_box(to_body, union_local)


def _stored_thickness_bounds(mesh, size_rest_max, size_rest_min=None):
    """Conservative ``(t_min, t_max)`` from a valid stored ``flesh_thickness`` point-float attribute.

    ``t_max`` uses the upper bound ``size_rest_max``; ``t_min`` (denominator in Pass 2 bulge) uses the
    non-loose lower bound ``size_rest_min`` (or ``None`` when unprovable).
    """
    attrs = getattr(mesh, "attributes", None)
    if attrs is None or not hasattr(attrs, "get"):
        return None, None
    attr = attrs.get("flesh_thickness")
    if attr is None or getattr(attr, "domain", None) != "POINT" or getattr(attr, "data_type", None) != "FLOAT":
        return None, None
    data = getattr(attr, "data", None)
    count = len(mesh.vertices)
    if data is None or len(data) != count or count == 0:
        return None, None
    if hasattr(data, "foreach_get"):
        import numpy
        arr = numpy.empty(count, dtype=numpy.float32)
        data.foreach_get("value", arr)
        valid = arr[numpy.isfinite(arr) & (arr > 0.0)]
        if len(valid) == 0:
            return 0.0, 0.0
        # Match MOD_flesh.cc:1991: nth_element at len // 2.
        sorted_vals = numpy.sort(valid.astype(numpy.float64))
        median = float(sorted_vals[len(sorted_vals) // 2])
        min_val, max_val = float(sorted_vals[0]), float(sorted_vals[-1])
    else:
        vals = [float(item.value) for item in data if _finite_number(getattr(item, "value", None)) and item.value > 0.0]
        if not vals:
            return 0.0, 0.0
        vals.sort()
        median = vals[len(vals) // 2]
        min_val, max_val = vals[0], vals[-1]
    most_max = min(median * THICKNESS_MAX_RATIO, size_rest_max)
    t_max = min(max_val, most_max)
    if size_rest_min is None:
        return None, t_max
    most_min = min(median * THICKNESS_MAX_RATIO, size_rest_min)
    t_min = min(min_val, most_min) * (1.0 - 1e-5)
    return t_min, t_max


def _non_loose_rest_diagonal_min(mesh):
    """Conservative lower bound on ``MOD_flesh.cc``'s ``size`` (diagonal of non-loose rest vertices), or None."""
    edges = getattr(mesh, "edges", None)
    if edges is None or len(edges) == 0:
        return 0.0
    coords = _points_coords(mesh.vertices)
    if coords is None:
        return None
    if hasattr(edges, "foreach_get") and hasattr(coords, "shape"):
        import numpy
        ev = numpy.empty(len(edges) * 2, dtype=numpy.int32)
        edges.foreach_get("vertices", ev)
        used = numpy.unique(ev)
        if len(used) == 0:
            return 0.0
        if int(used.min()) < 0 or int(used.max()) >= len(coords):
            return None
        sub = coords[used]
        if not numpy.isfinite(sub).all():
            return None
        box = (tuple(float(v) for v in sub.min(axis=0)), tuple(float(v) for v in sub.max(axis=0)))
    else:
        used = set()
        for edge in edges:
            ev = getattr(edge, "vertices", None)
            if ev is None or len(ev) < 2:
                return None
            used.add(int(ev[0]))
            used.add(int(ev[1]))
        if not used:
            return 0.0
        if min(used) < 0 or max(used) >= len(coords):
            return None
        box = _box_of_coords([coords[i] for i in sorted(used)])
        if box in (None, EMPTY):
            return None if box is None else 0.0
    diag = _box_diag(box)
    return max(0.0, diag * (1.0 - 1e-5)) if math.isfinite(diag) else None


def _mesh_surface_area(mesh):
    """Total polygon surface area of ``mesh`` in local space, or None if unavailable."""
    polygons = getattr(mesh, "polygons", None)
    if polygons is None:
        return None
    count = len(polygons)
    if count == 0:
        return 0.0
    if hasattr(polygons, "foreach_get"):
        import numpy
        areas = numpy.empty(count, dtype=numpy.float32)
        polygons.foreach_get("area", areas)
        if not numpy.isfinite(areas).all():
            return None
        return float(areas.astype(numpy.float64).sum())
    total = 0.0
    for poly in polygons:
        area = getattr(poly, "area", None)
        if not _finite_number(area):
            return None
        total += float(area)
    return total


def _rest_diagonal(mesh, base_box, prop_box):
    """Provable upper bound on ``MOD_flesh.cc``'s ``size`` (diagonal of rest positions)."""
    diag = _box_diag(base_box)
    if prop_box not in (None, EMPTY):
        diag = max(diag, _box_diag(prop_box))
    if getattr(getattr(mesh, "shape_keys", None), "key_blocks", None):
        raw_box = _box_of_coords(_points_coords(mesh.vertices))
        if raw_box is None:
            return None
        if raw_box != EMPTY:
            diag = max(diag, _box_diag(raw_box))
    attrs = getattr(mesh, "attributes", None)
    if attrs is not None and hasattr(attrs, "get"):
        rest = attrs.get("rest_position")
        if rest is not None and getattr(rest, "domain", None) == "POINT" and getattr(rest, "data_type", None) == "FLOAT_VECTOR":
            data = getattr(rest, "data", None)
            if data is not None and len(data) == len(mesh.vertices) and len(data) > 0:
                if hasattr(data, "foreach_get"):
                    import numpy
                    arr = numpy.empty(len(data) * 3, dtype=numpy.float32)
                    data.foreach_get("vector", arr)
                    arr = arr.reshape(-1, 3).astype(numpy.float64)
                    if not numpy.isfinite(arr).all():
                        return None
                    rbox = (tuple(float(v) for v in arr.min(axis=0)), tuple(float(v) for v in arr.max(axis=0)))
                else:
                    pts = [_finite_vec3(item.vector) for item in data]
                    if any(p is None for p in pts):
                        return None
                    rbox = _box_of_coords(pts)
                if rbox not in (None, EMPTY):
                    diag = max(diag, _box_diag(rbox))
    return diag * (1.0 + 1e-5)


def body_flesh_bounds(body, flesh_modifier):
    """Proven body bounds entering ``flesh_modifier`` (in body local space), or None if not provable."""
    if body is None or getattr(body, "type", None) != "MESH" or _virtual_deform(body):
        return None
    body_world = world_matrix(body)
    if body_world is None or not invertible_basis(body_world):
        return None
    base_box, base_exact = local_mesh_extents(body, strict_keys=False)
    if base_box is None:
        return None
    if base_box == EMPTY:
        return {"empty": True, "body_world": body_world}
    # Propagate through every modifier before flesh_modifier in both viewport and render stacks.
    prefix = []
    for mod in getattr(body, "modifiers", ()) or ():
        if mod == flesh_modifier:
            break
        prefix.append(mod)
    union_box = EMPTY
    topology_kept = True
    has_shape_keys = bool(getattr(getattr(body.data, "shape_keys", None), "key_blocks", None))
    area_exact = not has_shape_keys
    for visible in ("show_viewport", "show_render"):
        box, exact = base_box, base_exact
        for mod in prefix:
            if not getattr(mod, visible, True):
                continue
            if mod.type not in _TOPOLOGY_PRESERVING:
                topology_kept = False
            if mod.type not in _EXACT_BOX_MODIFIERS:
                # Only REST-pose Armature preserves surface area exactly without per-vertex weights.
                if not (mod.type == "ARMATURE"
                        and getattr(getattr(getattr(mod, "object", None), "data", None), "pose_position", "POSE") == "REST"):
                    area_exact = False
            box, exact = propagate_modifier_box(body, mod, box, exact, obj_world=body_world, allow_armature=True)
            if box is None:
                return None
        union_box = _box_union(union_box, box)
    if union_box in (None, EMPTY):
        return None if union_box is None else {"empty": True, "body_world": body_world}
    size_rest = _rest_diagonal(body.data, base_box, union_box)
    if size_rest is None:
        return None
    attrs = getattr(body.data, "attributes", None)
    has_custom_rest = attrs is not None and hasattr(attrs, "get") and attrs.get("rest_position") is not None
    size_rest_min = (
        _non_loose_rest_diagonal_min(body.data)
        if (topology_kept and not has_shape_keys and not has_custom_rest)
        else None
    )
    t_min, t_max = _stored_thickness_bounds(body.data, size_rest, size_rest_min) if topology_kept else (None, None)
    if t_max is None:
        t_max = size_rest
    rest_equals_input = area_exact and topology_kept and not has_custom_rest
    area = _mesh_surface_area(body.data) if (area_exact and topology_kept) else None
    return {
        "empty": False,
        "body_world": body_world,
        "box": union_box,
        "t_max": t_max,
        "t_min": t_min,
        "area": area,
        "rest_equals_input": rest_equals_input,
    }


def classify_flesh_colliders(body, flesh_modifier, members, collider_kinds):
    """Return ``(total, k1, kb, k3)`` for ``flesh_modifier`` against ``members`` using MOD_flesh.cc's AABB tests.

    * ``total``: number of distinct collider objects (``type in collider_kinds``).
    * ``k1``: colliders that can pass Pass 1's ``inside_bounds(collider.bounds, p, 0.5 * thickness)``.
    * ``kb``: colliders that can pass Pass 3's ``blocks(collider, p, grow, gap)`` after Pass 2.
    * ``k3``: colliders that can pass Pass 3's ``exit_point`` / ``outside_all`` / ``judge_clearance``.
    Any unbounded body fails closed to ``(total, total, total, total)``; any unbounded collider is
    counted in ``k1``, ``kb`` and ``k3``.
    """
    seen = set()
    colliders = []
    for obj in members:
        if getattr(obj, "type", None) not in collider_kinds:
            continue
        if obj == body:
            continue
        key = int(getattr(obj, "session_uid", 0)) or id(obj)
        if key not in seen:
            seen.add(key)
            colliders.append(obj)
    total = len(colliders)
    if total == 0:
        return 0, 0, 0, 0
    info = body_flesh_bounds(body, flesh_modifier)
    if info is None:
        return total, total, total, total
    if info["empty"]:
        return total, 0, 0, 0
    body_world = info["body_world"]
    body_box = info["box"]
    t_max = info["t_max"]
    t_min = info["t_min"]
    area = info["area"]

    strength = float(getattr(flesh_modifier, "strength", 1.0))
    joint_bulge = float(getattr(flesh_modifier, "joint_bulge", 1.0))
    joint_tighten = float(getattr(flesh_modifier, "joint_tighten", 0.3))
    collider_influence = float(getattr(flesh_modifier, "collider_influence", 1.0))
    contact_bulge = float(getattr(flesh_modifier, "contact_bulge", 1.0))
    bulge_radius = float(getattr(flesh_modifier, "bulge_radius", 0.6))
    softness = float(getattr(flesh_modifier, "softness", 0.3))
    if not all(math.isfinite(v) for v in (strength, joint_bulge, joint_tighten, collider_influence,
                                          contact_bulge, bulge_radius, softness)):
        return total, total, total, total

    # 1. Joint push expansion before deform_contact (MOD_flesh.cc:752): |push| <= MAX_PUSH * 0.5 * thickness.
    joints = strength > 0.0 and (joint_bulge > 0.0 or joint_tighten > 0.0)
    joint_margin = (0.5 * MAX_PUSH * t_max) if joints else 0.0
    post_joint_box = _box_grow(body_box, joint_margin)
    # 2. Pass 1: deepest_inside tests inside_bounds(collider.bounds, p, 0.5 * thickness) (MOD_flesh.cc:1540).
    pass1_grow = 0.5 * t_max

    col_boxes = [collider_body_space_box(body_world, col) for col in colliders]
    pass1_indices = []
    for idx, cbox in enumerate(col_boxes):
        if cbox == EMPTY:
            continue
        if cbox is None or _boxes_overlap(post_joint_box, cbox, pass1_grow):
            pass1_indices.append(idx)
    k1 = len(pass1_indices)
    if k1 == 0:
        # Contact is guaranteed empty -> Pass 2 and Pass 3 never execute!
        return total, 0, 0, 0

    # 3. Pass 2 bulge/dip displacement bound L_max (MOD_flesh.cc:1602-1676).
    press = strength * collider_influence
    # Post-joint surface area equals body.data's area only when deform_joints cannot move any vertex.
    contact_area = area if ((not joints) or info["rest_equals_input"]) else None
    l_max = None
    if press <= 0.0 or (contact_bulge <= 0.0 and softness <= 0.0):
        l_max = 0.0
    elif all(col_boxes[idx] is not None for idx in pass1_indices):
        d_max = max(max(_box_diag(col_boxes[idx]), 0.5 * t_max) for idx in pass1_indices)
        dent_max = (press * d_max) if softness > 0.0 else 0.0
        if contact_bulge <= 0.0:
            l_max = dent_max
        elif t_min is not None and t_min > 0.0 and contact_area is not None and bulge_radius > 0.0:
            ring_min = max(0.5 * t_min * bulge_radius, 1e-9)
            r_max = math.sqrt(max(contact_area, 0.0) / math.pi)
            # area / holds <= (1 / (2 * RING_P0)) * (r_max / ring_min) = (15/16) * (r_max / ring_min)
            rise_max = press * contact_bulge * d_max * (0.5 / RING_P0) * (r_max / ring_min)
            if math.isfinite(rise_max) and math.isfinite(dent_max):
                l_max = max(rise_max, dent_max)
        elif t_min == 0.0 and t_max == 0.0:
            l_max = 0.0

    if l_max is None or not math.isfinite(l_max):
        # Pass 2 bulge cannot be bounded statically -> fail closed for Pass 3.
        return total, k1, total, total

    post_pass2_box = _box_grow(post_joint_box, l_max)
    # 4. Pass 3 entry blocking() & fallback outer blocks(): grow = 0.5 * thickness (gap = 0.002 * thickness < grow).
    block_grow = 0.5 * t_max
    blocking_indices = []
    for idx, cbox in enumerate(col_boxes):
        if cbox == EMPTY:
            continue
        if cbox is None or _boxes_overlap(post_pass2_box, cbox, block_grow):
            blocking_indices.append(idx)
    kb = max(k1, len(blocking_indices))

    # 5. Pass 3 exit_point / outside_all / judge_clearance reach:
    #    - exit ray travels <= EXIT_REACH * T_max + gap, then outside_all grows by 0.5 * T_max
    #    - fallback candidate sits on a blocking collider's surface + gap, then judge_clearance grows by 0.5 * T_max.
    exit_grow = (EXIT_REACH + SURFACE_GAP + 0.5) * t_max
    fallback_grow = (0.5 + SURFACE_GAP) * t_max
    blocking_boxes = [col_boxes[idx] for idx in blocking_indices if col_boxes[idx] not in (None, EMPTY)]
    has_unbounded_blocker = any(col_boxes[idx] is None for idx in blocking_indices)
    if has_unbounded_blocker:
        return total, k1, kb, total
    pass3_count = 0
    for idx, cbox in enumerate(col_boxes):
        if cbox == EMPTY:
            continue
        if cbox is None or _boxes_overlap(post_pass2_box, cbox, exit_grow):
            pass3_count += 1
        elif any(_boxes_overlap(bbox, cbox, fallback_grow) for bbox in blocking_boxes):
            pass3_count += 1
    k3 = max(kb, pass3_count)
    return total, k1, kb, k3
