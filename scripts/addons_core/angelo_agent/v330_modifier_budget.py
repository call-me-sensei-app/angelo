# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sound pre-evaluation budgets for widened ARRAY, BOOLEAN, and DISPLACE modifiers.

Moved out of ``action_budget.py`` so ``action_budget.py`` stays <= 500 lines while
bounding ARRAY FIT_LENGTH/FIT_CURVE/caps, BOOLEAN COLLECTION members, and DISPLACE pointers.
"""

import math

from .action_context import _check_counts
from .action_schema_types import MAX_EVALUATED_VERTICES
from .refusal_codes import RefusalError

MAX_ARRAY_FIT_COUNT, MAX_ARRAY_FIXED_COUNT = 256, 1024
MAX_CURVE_SPLINES, MAX_CURVE_POINTS, MAX_BOOL_COLLECTION_MEMBERS = 256, 8192, 64
_BBOX_PRESERVING_MODIFIERS = frozenset({
    "TRIANGULATE", "WEIGHTED_NORMAL", "NORMAL_EDIT", "DATA_TRANSFER", "UV_PROJECT", "UV_WARP",
    "VERTEX_WEIGHT_EDIT", "VERTEX_WEIGHT_MIX", "VERTEX_WEIGHT_PROXIMITY", "EDGE_SPLIT",
})


def _mat4_rows(m):
    return [[float(m[r][c]) for c in range(4)] for r in range(4)]


def _det3(m):
    a, b, c = m[0], m[1], m[2]
    return (a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0]))


def _xform_pt(mw, co):
    x, y, z = float(co[0]), float(co[1]), float(co[2])
    r0, r1, r2 = mw[0], mw[1], mw[2]
    return (
        float(r0[0]) * x + float(r0[1]) * y + float(r0[2]) * z + float(r0[3]),
        float(r1[0]) * x + float(r1[1]) * y + float(r1[2]) * z + float(r1[3]),
        float(r2[0]) * x + float(r2[1]) * y + float(r2[2]) * z + float(r2[3]),
    )


def _invert_4x4(m):
    if hasattr(m, "inverted") and callable(m.inverted):
        return m.inverted()
    a = _mat4_rows(m)
    aug = [a[r] + [1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]
    for col in range(4):
        piv = max(range(col, 4), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            raise ValueError("Singular matrix")
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        aug[col] = [v / div for v in aug[col]]
        for r in range(4):
            if r != col and aug[r][col] != 0.0:
                f = aug[r][col]
                aug[r] = [aug[r][c] - f * aug[col][c] for c in range(8)]
    return [row[4:] for row in aug]


def _relative_translation(obj_mw, off_mw):
    try:
        inv = _invert_4x4(obj_mw)
    except ValueError as exc:
        raise RefusalError("ARRAY offset object requires a non-singular host matrix_world", code="VALIDATION") from exc
    if hasattr(inv, "__matmul__") and hasattr(off_mw, "to_translation"):
        rel = inv @ off_mw
        t = rel.to_translation()
        return float(t[0]), float(t[1]), float(t[2])
    a, b = _mat4_rows(inv), _mat4_rows(off_mw)
    return tuple(sum(a[r][k] * b[k][3] for k in range(4)) for r in range(3))


def _local_mesh_dimensions(obj):
    verts = getattr(getattr(obj, "data", None), "vertices", None)
    if verts and len(verts):
        return tuple(max(float(v.co[k]) for v in verts) - min(float(v.co[k]) for v in verts) for k in range(3))
    return tuple(abs(float(getattr(obj, "dimensions", (0.0, 0.0, 0.0))[k])) for k in range(3))


def _cubic_bezier_len(p0, h0, h1, p1, steps=16):
    total, prev = 0.0, p0
    for s in range(1, steps + 1):
        t, u = s / steps, 1.0 - s / steps
        pt = tuple(u ** 3 * p0[k] + 3 * u * u * t * h0[k] + 3 * u * t * t * h1[k] + t ** 3 * p1[k] for k in range(3))
        total += math.dist(prev, pt); prev = pt
    return total


def _spline_len(splines, transform_fn):
    total, total_pts = 0.0, 0
    for sp in splines:
        pts = list(sp.bezier_points) if sp.type == "BEZIER" else list(sp.points)
        total_pts += len(pts)
        if total_pts > MAX_CURVE_POINTS:
            raise RefusalError("ARRAY curve control points exceed bounded limit", code="LIMIT_EXCEEDED")
        if len(pts) < 2: continue
        segs = len(pts) if sp.use_cyclic_u else len(pts) - 1
        if sp.type == "BEZIER":
            res = max(4, min(32, int(getattr(sp, "resolution_u", 12))))
            total += sum(_cubic_bezier_len(transform_fn(pts[i].co), transform_fn(pts[i].handle_right),
                                           transform_fn(pts[(i + 1) % len(pts)].handle_left),
                                           transform_fn(pts[(i + 1) % len(pts)].co), steps=res) for i in range(segs))
        else:
            total += sum(math.dist(transform_fn(pts[i].co), transform_fn(pts[(i + 1) % len(pts)].co)) for i in range(segs))
    return total


def curve_arc_length(curve_obj):
    """World-space piecewise-sampled arc length of a staged CURVE object."""
    if getattr(curve_obj, "type", None) != "CURVE" or getattr(curve_obj, "data", None) is None:
        raise RefusalError("ARRAY FIT_CURVE requires a staged CURVE object", code="VALIDATION")
    for mod in getattr(curve_obj, "modifiers", None) or ():
        if getattr(mod, "show_viewport", True):
            raise RefusalError(f"ARRAY FIT_CURVE curve cannot have enabled modifier {getattr(mod, 'type', '')!r}", code="UNSUPPORTED")
    splines = list(getattr(curve_obj.data, "splines", ()))
    if len(splines) > MAX_CURVE_SPLINES:
        raise RefusalError("ARRAY curve spline count exceeds bounded limit", code="LIMIT_EXCEEDED")
    mw = getattr(curve_obj, "matrix_world", None)
    if mw is not None:
        world_len = _spline_len(splines, lambda co: _xform_pt(mw, co))
        local_len = _spline_len(splines, lambda co: (float(co[0]), float(co[1]), float(co[2])))
        avg_scale = abs(_det3(_mat4_rows(mw))) ** (1.0 / 3.0)
        total = max(world_len, avg_scale * local_len)
    else:
        sx, sy, sz = (abs(float(c)) for c in getattr(curve_obj, "scale", (1.0, 1.0, 1.0)))
        total = _spline_len(splines, lambda co: (float(co[0]) * sx, float(co[1]) * sy, float(co[2]) * sz))
    if not math.isfinite(total):
        raise RefusalError("ARRAY FIT_CURVE computed nonfinite curve length", code="VALIDATION")
    return total


def _array_step_length(obj, use_rel, rel_disp, use_const, const_disp, use_obj_off, off_obj):
    dx = dy = dz = 0.0
    if use_rel:
        lx, ly, lz = _local_mesh_dimensions(obj)
        dx, dy, dz = dx + lx * float(rel_disp[0]), dy + ly * float(rel_disp[1]), dz + lz * float(rel_disp[2])
    if use_const:
        dx, dy, dz = dx + float(const_disp[0]), dy + float(const_disp[1]), dz + float(const_disp[2])
    if use_obj_off and off_obj is not None:
        obj_mw, off_mw = getattr(obj, "matrix_world", None), getattr(off_obj, "matrix_world", None)
        if obj_mw is not None and off_mw is not None:
            tx, ty, tz = _relative_translation(obj_mw, off_mw)
        else:
            ol, tl = getattr(obj, "location", (0.0, 0.0, 0.0)), getattr(off_obj, "location", (0.0, 0.0, 0.0))
            sc = getattr(obj, "scale", (1.0, 1.0, 1.0))
            if any(abs(float(s)) < 1e-9 for s in sc):
                raise RefusalError("ARRAY offset object requires a non-singular host scale", code="VALIDATION")
            tx, ty, tz = ((float(tl[k]) - float(ol[k])) / float(sc[k]) for k in range(3))
        dx, dy, dz = dx + tx, dy + ty, dz + tz
    step = math.sqrt(dx * dx + dy * dy + dz * dz)
    if not math.isfinite(step):
        raise RefusalError("ARRAY offset step is nonfinite", code="VALIDATION")
    return step


def array_modifier_bound(context, obj, settings, is_dict, bound, visiting, render, modifier_bound_fn):
    """Sound pre-evaluation bound for widened ARRAY (FIXED_COUNT / FIT_LENGTH / FIT_CURVE + caps)."""
    get = (lambda k, d=None: settings.get(k, d)) if is_dict else (lambda k, d=None: getattr(settings, k, d))
    res = lambda k: (context.resolve(get(k)) if (is_dict and get(k) is not None) else get(k))
    fit_type = get("fit_type", "FIXED_COUNT")
    curve, off_obj, start_cap, end_cap = res("curve"), res("offset_object"), res("start_cap"), res("end_cap")
    use_obj_off = bool(get("use_object_offset", False))

    if curve is not None and (fit_type == "FIT_CURVE" or is_dict): context.assert_staged(curve)
    if off_obj is not None and (use_obj_off or is_dict): context.assert_staged(off_obj)
    cap_bound = 0
    for cap in (start_cap, end_cap):
        if cap is not None:
            context.assert_staged(cap)
            if getattr(cap, "type", None) != "MESH":
                raise RefusalError("ARRAY start_cap/end_cap must be staged MESH objects", code="VALIDATION")
            cap_bound += modifier_bound_fn(context, cap, visiting=visiting, render=render)

    if fit_type == "FIXED_COUNT":
        count = int(get("count", 2))
        if count > MAX_ARRAY_FIXED_COUNT:
            raise RefusalError("Existing array count is outside the bounded native capability", code="LIMIT_EXCEEDED")
    elif fit_type in ("FIT_LENGTH", "FIT_CURVE"):
        use_rel = bool(get("use_relative_offset", True))
        if use_rel:
            for prev_mod in getattr(obj, "modifiers", None) or ():
                if not is_dict and prev_mod == settings:
                    break
                if getattr(prev_mod, "show_viewport", True) and getattr(prev_mod, "type", "") not in _BBOX_PRESERVING_MODIFIERS:
                    raise RefusalError(
                        f"ARRAY {fit_type} with use_relative_offset=True cannot follow geometry-changing modifier {getattr(prev_mod, 'type', '')!r}",
                        code="UNSUPPORTED",
                    )
        if fit_type == "FIT_CURVE" and curve is None:
            raise RefusalError("ARRAY FIT_CURVE requires a staged curve object", code="VALIDATION")
        target_len = curve_arc_length(curve) if fit_type == "FIT_CURVE" else float(get("fit_length", 0.0))
        step = _array_step_length(
            obj, use_rel, get("relative_offset_displace", (1.0, 0.0, 0.0)),
            bool(get("use_constant_offset", False)), get("constant_offset_displace", (0.0, 0.0, 0.0)),
            use_obj_off, off_obj,
        )
        if step < 1e-6:
            raise RefusalError(f"ARRAY {fit_type} requires a nonzero offset step", code="VALIDATION")
        count = max(1, int(math.ceil(target_len / step)) + 1)
        if count > MAX_ARRAY_FIT_COUNT:
            raise RefusalError(f"ARRAY {fit_type} instance bound ({count}) exceeds cap ({MAX_ARRAY_FIT_COUNT})", code="LIMIT_EXCEEDED")
    else:
        raise RefusalError(f"Unsupported ARRAY fit_type: {fit_type!r}", code="UNSUPPORTED")

    total = bound * count + cap_bound
    if total > MAX_EVALUATED_VERTICES:
        raise RefusalError("ARRAY modifier exceeds the conservative evaluated topology budget", code="LIMIT_EXCEEDED")
    return total


def _collection_member_bound(context, member, visiting, render, modifier_bound_fn):
    stage_col = getattr(context, "collection", None)
    is_preflight = stage_col is None
    if (not is_preflight and member not in context.owned_ids) or getattr(member, "library", None) is not None or getattr(member, "override_library", None) is not None:
        raise RefusalError("BOOLEAN collection members must be stage-owned local meshes", code="UNSUPPORTED")
    mesh = member.data
    if mesh is None or (not is_preflight and mesh not in context.owned_ids) or getattr(mesh, "library", None) is not None:
        raise RefusalError("BOOLEAN collection member mesh must be stage-owned", code="UNSUPPORTED")
    _check_counts(len(mesh.vertices), len(mesh.edges), len(mesh.polygons))
    if stage_col is not None and stage_col.objects.get(member.name) == member:
        return modifier_bound_fn(context, member, visiting=visiting, render=render)
    work = max(len(mesh.vertices), 2 * len(mesh.edges), 4 * len(mesh.polygons), len(mesh.loops))
    if getattr(member, "modifiers", None):
        from .action_flesh_dependencies import collider_modifier_problem, collider_stack_bound
        from .action_budget import _subdivision_factor, bevel_factor
        if (problem := next(filter(None, map(collider_modifier_problem, member.modifiers)), None)):
            raise RefusalError(f"BOOLEAN collection member {member.name[:48]!r}: {problem}", code="UNSUPPORTED")
        work = collider_stack_bound(
            member, work, _subdivision_factor, bevel_factor, MAX_EVALUATED_VERTICES,
            lambda: (_ for _ in ()).throw(RefusalError("BOOLEAN collection exceeds topology budget", code="LIMIT_EXCEEDED")),
        )
    return work


def boolean_modifier_bound(context, obj, settings, is_dict, bound, visiting, render, modifier_bound_fn):
    """Sound pre-evaluation bound for widened BOOLEAN (OBJECT or COLLECTION)."""
    op_type = (settings.get("operand_type") or ("COLLECTION" if settings.get("collection") else "OBJECT")) if is_dict else getattr(settings, "operand_type", "OBJECT")
    if op_type == "OBJECT":
        operand = context.resolve(settings["operand"]) if is_dict else settings.object
        if operand is None:
            raise RefusalError("Boolean modifiers require a staged operand", code="VALIDATION")
        context.assert_staged(operand)
        ob = modifier_bound_fn(context, operand, visiting=visiting, render=render)
        return bound + ob + min(bound, ob)
    if op_type == "COLLECTION":
        if is_dict:
            from .action_modifiers import boolean_collection
            col = boolean_collection(context, obj, settings.get("collection"))
        else:
            col = settings.collection
            if col is not None and col not in context.owned_ids:
                if hasattr(context, "track_reference_id") and getattr(col, "name", None):
                    from .action_modifiers import boolean_collection
                    col = boolean_collection(context, obj, col.name)
                    settings.collection = col
                elif getattr(col, "library", None) is not None or str(getattr(col, "name", "")).startswith("__angelo_"):
                    raise RefusalError("Boolean COLLECTION modifier requires a local non-internal collection", code="VALIDATION")
        if col is None or (hasattr(context, "track_reference_id") and col not in context.owned_ids):
            raise RefusalError("Boolean COLLECTION modifier requires a stage-owned collection", code="VALIDATION")
        col_bound, n_mesh = 0, 0
        for member in col.all_objects:
            if getattr(member, "type", None) != "MESH":
                continue
            if member == obj:
                raise RefusalError("Boolean collection cannot include the modified object itself", code="VALIDATION")
            n_mesh += 1
            if n_mesh > MAX_BOOL_COLLECTION_MEMBERS:
                raise RefusalError("Boolean collection exceeds member count limit", code="LIMIT_EXCEEDED")
            col_bound += _collection_member_bound(context, member, visiting, render, modifier_bound_fn)
            if bound + col_bound + min(bound, col_bound) > MAX_EVALUATED_VERTICES:
                raise RefusalError("Boolean COLLECTION modifier exceeds evaluated topology budget", code="LIMIT_EXCEEDED")
        return bound + col_bound + min(bound, col_bound)
    raise RefusalError(f"Unsupported BOOLEAN operand_type: {op_type!r}", code="UNSUPPORTED")


def displace_modifier_bound(context, settings, is_dict):
    """Verify staged object dependency for widened DISPLACE modifier."""
    tex_obj = (context.resolve(settings["texture_object"]) if settings.get("texture_object") is not None else None) if is_dict else getattr(settings, "texture_coords_object", None)
    if tex_obj is not None:
        context.assert_staged(tex_obj)
