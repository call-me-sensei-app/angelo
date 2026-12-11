# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Curve path length bounds, Array fit count/box bounds and modifier box propagation for Flesh."""

import math
import struct

from .refusal_codes import RefusalError
from .flesh_bounds_math import (
    ARRAY_MIN_OFFSET, EMPTY, MAX_COLLIDER_ARRAY_COUNT, _EXACT_BOX_MODIFIERS, _HULL_BOX_MODIFIERS,
    _finite_number, _finite_vec3, _has_animation, _mat4_inv, _mat4_mul, _mat4_point,
    _nurbs_point_weight, _vec3_len, mat4_to_scale, world_matrix,
)
from .flesh_bounds_extents import _armature_box, _mirror_box


def _f32_round(x):
    try:
        v = struct.unpack("<f", struct.pack("<f", float(x)))[0]
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _f32_down(x):
    v = _f32_round(x)
    if v is None:
        return None
    if v > x:
        bits = struct.unpack("<I", struct.pack("<f", v))[0]
        if v > 0.0:
            bits -= 1
        elif v == 0.0:
            bits = 0x80000001
        else:
            bits += 1
        v = struct.unpack("<f", struct.pack("<I", bits))[0]
    return v if math.isfinite(v) else None


def _f32_up(x):
    v = _f32_round(x)
    if v is None:
        return None
    if v < x:
        bits = struct.unpack("<I", struct.pack("<f", v))[0]
        if v >= 0.0:
            bits = 1 if v == 0.0 else bits + 1
        else:
            bits -= 1
        v = struct.unpack("<f", struct.pack("<I", bits))[0]
    return v if math.isfinite(v) else None


def _iv_f32(x):
    lo, hi = _f32_down(x), _f32_up(x)
    return None if (lo is None or hi is None) else (lo, hi)


def _iv_add_f32(a, b):
    lo, hi = _f32_down(a[0] + b[0]), _f32_up(a[1] + b[1])
    return None if (lo is None or hi is None) else (lo, hi)


def _iv_sub_f32(a, b):
    lo, hi = _f32_down(a[0] - b[1]), _f32_up(a[1] - b[0])
    return None if (lo is None or hi is None) else (lo, hi)


def _iv_mul_f32(a, b):
    prods = (a[0] * b[0], a[0] * b[1], a[1] * b[0], a[1] * b[1])
    lo, hi = _f32_down(min(prods)), _f32_up(max(prods))
    return None if (lo is None or hi is None) else (lo, hi)


def _spline_control_length(spline):
    """Control-polygon length of one spline, or None if unsupported/non-finite/non-positive NURBS weight."""
    kind = getattr(spline, "type", "")
    cyclic = bool(getattr(spline, "use_cyclic_u", False))
    length = 0.0
    if kind == "BEZIER":
        pts = list(getattr(spline, "bezier_points", ()) or ())
        if len(pts) >= 2:
            count = len(pts) if cyclic else len(pts) - 1
            for idx in range(count):
                a, b = pts[idx], pts[(idx + 1) % len(pts)]
                p0, h0 = _finite_vec3(a.co), _finite_vec3(a.handle_right)
                h1, p1 = _finite_vec3(b.handle_left), _finite_vec3(b.co)
                if p0 is None or h0 is None or h1 is None or p1 is None:
                    return None
                length += (_vec3_len((h0[0] - p0[0], h0[1] - p0[1], h0[2] - p0[2]))
                           + _vec3_len((h1[0] - h0[0], h1[1] - h0[1], h1[2] - h0[2]))
                           + _vec3_len((p1[0] - h1[0], p1[1] - h1[1], p1[2] - h1[2])))
    elif kind in ("POLY", "NURBS"):
        pts = list(getattr(spline, "points", ()) or ())
        if kind == "NURBS":
            for pt in pts:
                if _nurbs_point_weight(pt) is None:
                    return None
        if len(pts) >= 2:
            count = len(pts) if cyclic else len(pts) - 1
            for idx in range(count):
                p0 = _finite_vec3(pts[idx].co)
                p1 = _finite_vec3(pts[(idx + 1) % len(pts)].co)
                if p0 is None or p1 is None:
                    return None
                length += _vec3_len((p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]))
    else:
        return None
    return length if math.isfinite(length) else None


def _first_spline_emits_anim_path(curve_ob):
    """True iff Blender's ``BKE_nurb_check_valid_u`` + ``BKE_anim_path_calc_data`` guarantees non-null path."""
    splines = list(getattr(getattr(curve_ob, "data", None), "splines", ()) or ())
    if not splines:
        return False
    first = splines[0]
    if getattr(first, "hide", False):
        return False
    kind = getattr(first, "type", "")
    if kind == "BEZIER":
        pts = list(getattr(first, "bezier_points", ()) or ())
        if len(pts) < 2 or int(getattr(first, "resolution_u", 12)) < 1:
            return False
    elif kind == "POLY":
        pts = list(getattr(first, "points", ()) or ())
        if len(pts) < 2:
            return False
    elif kind == "NURBS":
        pts = list(getattr(first, "points", ()) or ())
        pnts = len(pts)
        order = int(getattr(first, "order_u", 4))
        if pnts < 2 or order < 2 or pnts < order or int(getattr(first, "resolution_u", 12)) < 1:
            return False
        if getattr(first, "use_bezier_u", False):
            if getattr(first, "use_cyclic_u", False):
                if pnts % (order - 1) != 0:
                    return False
            elif not getattr(first, "use_endpoint_u", False) and pnts <= order:
                return False
    else:
        return False
    first_len = _spline_control_length(first)
    return first_len is not None and first_len > 0.0

def curve_path_length_bound(curve_obj):
    """Variation-diminishing convex-hull arc-length upper bound for ``Array`` ``FIT_CURVE``, or None if unbounded.

    Matches ``MOD_array.cc:490-496`` (``scale_fac * BKE_anim_path_get_length``) where ``anim_path`` uses
    the first non-empty centerline spline. Taking the max control-polygon length over all splines bounds
    ``anim_path`` unconditionally for Poly, Bezier and positive-weight NURBS splines.
    """
    if curve_obj is None or getattr(curve_obj, "type", None) != "CURVE":
        return None
    if len(getattr(curve_obj, "modifiers", ()) or ()) > 0:
        return None
    if _virtual_deform(curve_obj):
        return None
    data = getattr(curve_obj, "data", None)
    if data is None or getattr(data, "shape_keys", None) is not None or _has_animation(data):
        return None
    mw = world_matrix(curve_obj)
    if mw is None:
        return None
    scale_fac = mat4_to_scale(mw)
    if scale_fac is None:
        return None
    splines = list(getattr(data, "splines", ()) or ())
    if not splines:
        return 0.0
    max_len = 0.0
    for spline in splines:
        length = _spline_control_length(spline)
        if length is None:
            return None
        if length > max_len:
            max_len = length
    total = scale_fac * max_len * (1.0 + 1e-5)
    return total if math.isfinite(total) else None


def _virtual_deform(obj):
    return (getattr(obj, "parent", None) is not None
            and getattr(obj, "parent_type", "OBJECT") not in {"OBJECT", "VERTEX", "VERTEX_3", "BONE"})


def array_count_bound(obj, modifier, box, exact, *, obj_world=None):
    """Exact/upper copy count of an ``ARRAY`` modifier on a Flesh collider (``MOD_array.cc:459-550``).

    Supports ``FIXED_COUNT``, ``FIT_LENGTH`` and ``FIT_CURVE`` (without start/end caps).
    Fails closed when the step lower bound or curve length upper bound cannot be proven statically.
    """
    name = obj.name[:64]
    if getattr(modifier, "start_cap", None) is not None or getattr(modifier, "end_cap", None) is not None:
        raise RefusalError("FLESH collider %r: Array caps are not supported on a Flesh collider in this version"
                           % name, code="UNSUPPORTED")
    fit_type = getattr(modifier, "fit_type", "FIXED_COUNT")
    if fit_type == "FIXED_COUNT":
        count = int(modifier.count)
        if count > MAX_COLLIDER_ARRAY_COUNT:
            raise RefusalError("FLESH collider %r: Array count exceeds the bounded native capability (up to %d)"
                               % (name, MAX_COLLIDER_ARRAY_COUNT), code="LIMIT_EXCEEDED")
        return max(count, 1)
    if fit_type not in ("FIT_LENGTH", "FIT_CURVE"):
        raise RefusalError("FLESH collider %r: unsupported Array fit_type %r" % (name, fit_type), code="UNSUPPORTED")
    # Compute outward float32 interval for offset[3] matching MOD_array.cc:459-484 (guards float32 cancellation).
    use_const = bool(getattr(modifier, "use_constant_offset", False))
    use_rel = bool(getattr(modifier, "use_relative_offset", False))
    use_obj = bool(getattr(modifier, "use_object_offset", False)) and getattr(modifier, "offset_object", None) is not None
    t_iv = [(0.0, 0.0), (0.0, 0.0), (0.0, 0.0)]
    if use_const:
        cv = _finite_vec3(getattr(modifier, "constant_offset_displace", (0.0, 0.0, 0.0)))
        if cv is None:
            raise RefusalError("FLESH collider %r: Array constant offset is not finite" % name, code="VALIDATION")
        for a in range(3):
            iv = _iv_f32(cv[a])
            if iv is None:
                raise RefusalError("FLESH collider %r: Array constant offset overflows float32" % name, code="VALIDATION")
            t_iv[a] = _iv_add_f32(t_iv[a], iv)
            if t_iv[a] is None:
                raise RefusalError("FLESH collider %r: Array offset is not finite" % name, code="VALIDATION")
    if use_rel:
        rv = _finite_vec3(getattr(modifier, "relative_offset_displace", (1.0, 0.0, 0.0)))
        if rv is None:
            raise RefusalError("FLESH collider %r: Array relative offset is not finite" % name, code="VALIDATION")
        if rv != (0.0, 0.0, 0.0):
            if box == EMPTY:
                pass  # Empty input mesh has no bounds -> relative offset adds (0, 0, 0).
            elif box is None or not exact:
                raise RefusalError(
                    "FLESH collider %r: an Array (%s) with relative offset after modifiers or ambiguous shape keys "
                    "cannot bound its step length before evaluation" % (name, fit_type), code="UNSUPPORTED")
            else:
                has_keys = bool(getattr(getattr(getattr(obj, "data", None), "shape_keys", None), "key_blocks", None))
                for a in range(3):
                    lo_i = _iv_f32(box[0][a])
                    hi_i = _iv_f32(box[1][a])
                    rv_i = _iv_f32(rv[a])
                    if lo_i is None or hi_i is None or rv_i is None:
                        raise RefusalError("FLESH collider %r: Array relative offset overflows float32" % name,
                                           code="VALIDATION")
                    if has_keys:
                        pad = 8.0 * (2.0 ** -23) * max(1.0, abs(box[0][a]), abs(box[1][a]))
                        lo_i = _iv_sub_f32(lo_i, (pad, pad))
                        hi_i = _iv_add_f32(hi_i, (pad, pad))
                    span_i = None if (lo_i is None or hi_i is None) else _iv_sub_f32(hi_i, lo_i)
                    rel_i = None if span_i is None else _iv_mul_f32(rv_i, span_i)
                    t_iv[a] = None if rel_i is None else _iv_add_f32(t_iv[a], rel_i)
                    if t_iv[a] is None:
                        raise RefusalError("FLESH collider %r: Array offset is not finite" % name, code="VALIDATION")
    if use_obj:
        offset_ob = modifier.offset_object
        ow = world_matrix(obj) if obj_world is None else obj_world
        ew = world_matrix(offset_ob)
        ow_inv = _mat4_inv(ow) if ow is not None else None
        if ow is None or ew is None or ow_inv is None:
            raise RefusalError(
                "FLESH collider %r: an Array (%s) with an object offset whose transform is constrained or non-static "
                "cannot bound its step length before evaluation" % (name, fit_type), code="UNSUPPORTED")
        # MOD_array.cc:482: T(t) @ (obinv @ offset_ob_world) -> translation column is t + (obinv @ offset_ob_world)[3].
        rel_mat = _mat4_mul(ow_inv, ew)
        ow_norm = max(1.0, max(abs(v) for row in ow[:3] for v in row[:3]))
        inv_norm = max(1.0, max(abs(v) for row in ow_inv[:3] for v in row[:3]))
        pos_mag = max(1.0, max(abs(ow[k][3]) for k in range(3)), max(abs(ew[k][3]) for k in range(3)))
        obj_err = 32.0 * (2.0 ** -23) * ow_norm * inv_norm * inv_norm * pos_mag
        if not math.isfinite(obj_err):
            raise RefusalError("FLESH collider %r: Array object offset is not finite" % name, code="VALIDATION")
        for a in range(3):
            v = rel_mat[a][3]
            if not math.isfinite(v):
                raise RefusalError("FLESH collider %r: Array offset is not finite" % name, code="VALIDATION")
            iv = _iv_f32(v)
            iv = None if iv is None else _iv_add_f32(iv, (-obj_err, obj_err))
            t_iv[a] = None if iv is None else _iv_add_f32(t_iv[a], iv)
            if t_iv[a] is None:
                raise RefusalError("FLESH collider %r: Array offset is not finite" % name, code="VALIDATION")

    # Compute upper bound on target length (MOD_array.cc:388, 490-497).
    raw_len = float(getattr(modifier, "fit_length", 0.0))
    if not math.isfinite(raw_len):
        raise RefusalError("FLESH collider %r: Array fit length is not finite" % name, code="VALIDATION")
    length = max(raw_len, 0.0)
    if fit_type == "FIT_CURVE":
        curve_ob = getattr(modifier, "curve", None)
        if curve_ob is not None:
            curve_len = curve_path_length_bound(curve_ob)
            if curve_len is None:
                raise RefusalError(
                    "FLESH collider %r: an Array fitted to curve %r requires a modifier-free, shape-key-free Curve "
                    "with a static transform and positive NURBS weights" % (name, curve_ob.name[:64]),
                    code="UNSUPPORTED")
            # Keep fit_length unless first spline is guaranteed to emit a non-empty anim_path (MOD_array.cc:493).
            length = curve_len if (curve_len > 0.0 and _first_spline_emits_anim_path(curve_ob)) else max(length, curve_len)

    # Exact zero step: only when all three float32 intervals are identically [0, 0].
    if all(lo == 0.0 and hi == 0.0 for lo, hi in t_iv):
        return 1
    # Lower bound on dist over the float32 intervals to absorb rounding and cancellation.
    min_abs = tuple(0.0 if (lo <= 0.0 <= hi) else min(abs(lo), abs(hi)) for lo, hi in t_iv)
    dist = _vec3_len(min_abs)
    dist_low = dist * (1.0 - 1e-5) - 1e-7
    if dist_low <= ARRAY_MIN_OFFSET:
        raise RefusalError(
            "FLESH collider %r: Array (%s) offset distance (%.3g) is too small to bound copy count safely"
            % (name, fit_type, dist), code="LIMIT_EXCEEDED")
    # MOD_array.cc:512: int((length + 1e-6) / dist + 1); +2 absorbs float32 rounding on length and dist.
    count_bound = int(math.floor((length + ARRAY_MIN_OFFSET) / dist_low)) + 2
    if count_bound > MAX_COLLIDER_ARRAY_COUNT:
        raise RefusalError(
            "FLESH collider %r: Array (%s) count bound (%d) exceeds the bounded native capability (up to %d)"
            % (name, fit_type, count_bound, MAX_COLLIDER_ARRAY_COUNT), code="LIMIT_EXCEEDED")
    return max(count_bound, 1)


def _array_box(modifier, box, exact, count):
    """Propagate local AABB across a pure-translation Array modifier (no object offset, no caps)."""
    if box in (None, EMPTY) or count <= 1:
        return box, exact
    if getattr(modifier, "start_cap", None) is not None or getattr(modifier, "end_cap", None) is not None:
        return None, False
    if bool(getattr(modifier, "use_object_offset", False)) and getattr(modifier, "offset_object", None) is not None:
        return None, False
    use_const = bool(getattr(modifier, "use_constant_offset", False))
    use_rel = bool(getattr(modifier, "use_relative_offset", False))
    cv = _finite_vec3(getattr(modifier, "constant_offset_displace", (0.0, 0.0, 0.0))) if use_const else (0.0, 0.0, 0.0)
    rv = _finite_vec3(getattr(modifier, "relative_offset_displace", (1.0, 0.0, 0.0))) if use_rel else (0.0, 0.0, 0.0)
    if cv is None or rv is None:
        return None, False
    lo, hi = list(box[0]), list(box[1])
    span = (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])
    copies_minus_one = count - 1
    step_exact = True
    for axis in range(3):
        if exact:
            lo_i, hi_i = _iv_f32(lo[axis]), _iv_f32(hi[axis])
            cv_i, rv_i = _iv_f32(cv[axis]), _iv_f32(rv[axis])
            span_i = None if (lo_i is None or hi_i is None) else _iv_sub_f32(hi_i, lo_i)
            rel_i = None if (span_i is None or rv_i is None) else _iv_mul_f32(rv_i, span_i)
            step_i = None if (rel_i is None or cv_i is None) else _iv_add_f32(cv_i, rel_i)
            if step_i is None:
                return None, False
            if step_i[0] != step_i[1]:
                step_exact = False
            lo[axis] = min(lo[axis], lo[axis] + copies_minus_one * step_i[0])
            hi[axis] = max(hi[axis], hi[axis] + copies_minus_one * step_i[1])
        else:
            # Actual input span is in [0, span[axis]], so relative shift has the sign of rv[axis].
            step_lo = cv[axis] + min(0.0, rv[axis] * span[axis])
            step_hi = cv[axis] + max(0.0, rv[axis] * span[axis])
            lo[axis] += min(0.0, copies_minus_one * step_lo)
            hi[axis] += max(0.0, copies_minus_one * step_hi)
    if not all(math.isfinite(v) for v in (*lo, *hi)):
        return None, False
    use_merge = bool(getattr(modifier, "use_merge_vertices", False))
    merge_tol = getattr(modifier, "merge_threshold", 0.01)
    merges = use_merge and (not _finite_number(merge_tol) or float(merge_tol) > 0.0)
    fit_exact = exact and step_exact and getattr(modifier, "fit_type", "FIXED_COUNT") == "FIXED_COUNT" and not merges
    return (tuple(lo), tuple(hi)), fit_exact


def propagate_modifier_box(obj, modifier, box, exact, *, obj_world=None, array_count=None, allow_armature=False):
    """Propagate ``(box, exact)`` across one enabled modifier; returns ``(None, False)`` if unbounded."""
    if box is None:
        return None, False
    kind = modifier.type
    if kind in _EXACT_BOX_MODIFIERS:
        return box, exact
    if kind in _HULL_BOX_MODIFIERS:
        return box, False
    if kind == "DECIMATE":
        # Only UNSUBDIV and DISSOLVE stay within the input convex hull; COLLAPSE solves unconstrained QEM.
        if getattr(modifier, "decimate_type", "COLLAPSE") in ("UNSUBDIV", "DISSOLVE"):
            return box, False
        return None, False
    if kind == "SMOOTH":
        factor = float(getattr(modifier, "factor", 0.5))
        if math.isfinite(factor) and 0.0 <= factor <= 1.0:
            return box, False
        return None, False
    if kind == "MIRROR":
        return _mirror_box(obj, modifier, box, exact, obj_world)
    if kind == "ARRAY":
        if array_count is None:
            try:
                array_count = array_count_bound(obj, modifier, box, exact, obj_world=obj_world)
            except RefusalError:
                return None, False
        return _array_box(modifier, box, exact, array_count)
    if kind == "ARMATURE" and allow_armature:
        return _armature_box(obj, modifier, box, obj_world), False
    return None, False


