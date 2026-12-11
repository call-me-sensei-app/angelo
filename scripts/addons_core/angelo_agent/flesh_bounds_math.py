# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Static local/body-space AABB bounds, extent propagation and Array fit bounds for Flesh.

Pure Python (no top-level ``bpy`` or ``numpy``). Every bound is provably conservative against
``MOD_flesh.cc`` and ``MOD_array.cc``; anything whose extents or transforms cannot be proven
before evaluation fails closed (returns ``None``).
"""

import math

from .refusal_codes import RefusalError

EMPTY = "EMPTY"
# Matches MOD_flesh.cc constants (verified against C++ in test_native_flesh_contact_budget.py).
THICKNESS_MAX_RATIO = 4.0
MAX_PUSH = 1.0
SURFACE_GAP = 0.002
EXIT_REACH = 2.0
RING_P0 = 8.0 / 15.0
RING_P1 = 1.0 / 6.0
# Matches MOD_array.cc / action_flesh_dependencies.py limits.
MAX_COLLIDER_ARRAY_COUNT = 1024
ARRAY_MIN_OFFSET = 1e-6
MAX_PARENT_DEPTH = 64

# Modifiers that never change vertex positions or bounding box.
_EXACT_BOX_MODIFIERS = frozenset({"TRIANGULATE", "EDGE_SPLIT", "WEIGHTED_NORMAL", "NORMAL_EDIT"})
# Modifiers whose output vertices always stay inside the input vertices' convex hull (and AABB).
# DECIMATE is handled separately: COLLAPSE solves unconstrained QEM outside the AABB.
_HULL_BOX_MODIFIERS = frozenset({"SUBSURF", "WELD", "MASK", "BUILD"})
# Pure deformers that preserve vertex count & attributes (never add/remove/reorder vertices).
_TOPOLOGY_PRESERVING = frozenset({"ARMATURE", "SMOOTH", "WEIGHTED_NORMAL", "NORMAL_EDIT"})
_SQRT1_3 = 1.0 / math.sqrt(3.0)


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _finite_vec3(vec):
    try:
        x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    except (TypeError, IndexError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    return (x, y, z)


def _mat4_rows(mat):
    """Convert any 4x4 matrix-like object to a tuple of 4 float64 rows, or None if non-finite."""
    try:
        rows = tuple(tuple(float(mat[r][c]) for c in range(4)) for r in range(4))
    except (TypeError, IndexError, ValueError):
        return None
    if not all(math.isfinite(v) for row in rows for v in row):
        return None
    return rows


def _mat4_identity():
    return (
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _mat4_mul(a, b):
    return tuple(
        tuple(sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4))
        for r in range(4)
    )


def _mat4_point(m, p):
    x, y, z = p
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def _mat3_vec(m, v):
    x, y, z = v
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z,
        m[1][0] * x + m[1][1] * y + m[1][2] * z,
        m[2][0] * x + m[2][1] * y + m[2][2] * z,
    )


def _vec3_len(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def invertible_basis(mat):
    """Exact double-precision port of MOD_flesh.cc::invertible_basis."""
    # Columns 0, 1, 2 are the x, y, z basis axes.
    x = (mat[0][0], mat[1][0], mat[2][0])
    y = (mat[0][1], mat[1][1], mat[2][1])
    z = (mat[0][2], mat[1][2], mat[2][2])
    size = _vec3_len(x) * _vec3_len(y) * _vec3_len(z)
    if not (math.isfinite(size) and size > 0.0):
        return False
    cx = x[1] * y[2] - x[2] * y[1]
    cy = x[2] * y[0] - x[0] * y[2]
    cz = x[0] * y[1] - x[1] * y[0]
    det = cx * z[0] + cy * z[1] + cz * z[2]
    return math.isfinite(det) and abs(det) > 1e-6 * size


def _mat3_inv(mat):
    """Inverse of the upper-left 3x3 basis of ``mat`` in float64, or None if singular."""
    if not invertible_basis(mat):
        return None
    a, b, c = mat[0][0], mat[0][1], mat[0][2]
    d, e, f = mat[1][0], mat[1][1], mat[1][2]
    g, h, i = mat[2][0], mat[2][1], mat[2][2]
    c00 = e * i - f * h
    c01 = -(d * i - f * g)
    c02 = d * h - e * g
    c10 = -(b * i - c * h)
    c11 = a * i - c * g
    c12 = -(a * h - b * g)
    c20 = b * f - c * e
    c21 = -(a * f - c * d)
    c22 = a * e - b * d
    det = a * c00 + b * c01 + c * c02
    if not (math.isfinite(det) and det != 0.0):
        return None
    inv_det = 1.0 / det
    rows = (
        (c00 * inv_det, c10 * inv_det, c20 * inv_det),
        (c01 * inv_det, c11 * inv_det, c21 * inv_det),
        (c02 * inv_det, c12 * inv_det, c22 * inv_det),
    )
    if not all(math.isfinite(v) for row in rows for v in row):
        return None
    return rows


def _mat4_inv(mat):
    inv3 = _mat3_inv(mat)
    if inv3 is None:
        return None
    tx, ty, tz = mat[0][3], mat[1][3], mat[2][3]
    nx = -(inv3[0][0] * tx + inv3[0][1] * ty + inv3[0][2] * tz)
    ny = -(inv3[1][0] * tx + inv3[1][1] * ty + inv3[1][2] * tz)
    nz = -(inv3[2][0] * tx + inv3[2][1] * ty + inv3[2][2] * tz)
    if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
        return None
    return (
        (inv3[0][0], inv3[0][1], inv3[0][2], nx),
        (inv3[1][0], inv3[1][1], inv3[1][2], ny),
        (inv3[2][0], inv3[2][1], inv3[2][2], nz),
        (0.0, 0.0, 0.0, 1.0),
    )


def collider_to_body(body_world, collider_world):
    """Exact float64 port of MOD_flesh.cc::collider_to_body, or None if either basis is singular."""
    if not invertible_basis(collider_world):
        return None
    body_inv = _mat3_inv(body_world)
    if body_inv is None:
        return None
    # basis = body_inv @ mat3(collider_world)
    b00 = sum(body_inv[0][k] * collider_world[k][0] for k in range(3))
    b01 = sum(body_inv[0][k] * collider_world[k][1] for k in range(3))
    b02 = sum(body_inv[0][k] * collider_world[k][2] for k in range(3))
    b10 = sum(body_inv[1][k] * collider_world[k][0] for k in range(3))
    b11 = sum(body_inv[1][k] * collider_world[k][1] for k in range(3))
    b12 = sum(body_inv[1][k] * collider_world[k][2] for k in range(3))
    b20 = sum(body_inv[2][k] * collider_world[k][0] for k in range(3))
    b21 = sum(body_inv[2][k] * collider_world[k][1] for k in range(3))
    b22 = sum(body_inv[2][k] * collider_world[k][2] for k in range(3))
    dx = collider_world[0][3] - body_world[0][3]
    dy = collider_world[1][3] - body_world[1][3]
    dz = collider_world[2][3] - body_world[2][3]
    lx = body_inv[0][0] * dx + body_inv[0][1] * dy + body_inv[0][2] * dz
    ly = body_inv[1][0] * dx + body_inv[1][1] * dy + body_inv[1][2] * dz
    lz = body_inv[2][0] * dx + body_inv[2][1] * dy + body_inv[2][2] * dz
    result = (
        (b00, b01, b02, lx),
        (b10, b11, b12, ly),
        (b20, b21, b22, lz),
        (0.0, 0.0, 0.0, 1.0),
    )
    if not all(math.isfinite(v) for row in result for v in row):
        return None
    return result


def mat4_to_scale(mat):
    """Exact float64 port of BLI_math_matrix_c::mat4_to_scale."""
    v = _mat3_vec(mat, (_SQRT1_3, _SQRT1_3, _SQRT1_3))
    scale = _vec3_len(v)
    return scale if math.isfinite(scale) else None


def _nurbs_point_weight(pt):
    """Read a NURBS SplinePoint weight in Blender 5.3 (pt.weight + 3-float co) or 4-float co stubs."""
    if hasattr(pt, "weight"):
        w = getattr(pt, "weight")
    else:
        co = getattr(pt, "co", ())
        if len(co) >= 4:
            w = co[3]
        else:
            return None
    try:
        wf = float(w)
    except (TypeError, ValueError):
        return None
    return wf if (math.isfinite(wf) and wf > 0.0) else None


def _has_animation(block):
    animation = getattr(block, "animation_data", None)
    if animation is None:
        return False
    return bool(getattr(animation, "action", None) is not None
                or getattr(animation, "action_tweak_storage", None) is not None
                or getattr(animation, "use_tweak_mode", False)
                or len(getattr(animation, "drivers", ()) or ())
                or len(getattr(animation, "nla_tracks", ()) or ()))


def _is_identity_deltas(obj):
    dl = getattr(obj, "delta_location", None)
    if dl is not None and any(float(v) != 0.0 for v in dl):
        return False
    ds = getattr(obj, "delta_scale", None)
    if ds is not None and any(float(v) != 1.0 for v in ds):
        return False
    de = getattr(obj, "delta_rotation_euler", None)
    if de is not None and any(float(v) != 0.0 for v in de):
        return False
    dq = getattr(obj, "delta_rotation_quaternion", None)
    if dq is not None and tuple(float(v) for v in dq) != (1.0, 0.0, 0.0, 0.0):
        return False
    return True


def _local_basis_matrix(obj):
    """Read current local matrix directly from RNA without relying on a potentially stale ``matrix_world``."""
    basis = getattr(obj, "matrix_basis", None)
    if basis is not None:
        return _mat4_rows(basis)
    # Stand-in fallback for host tests providing only location / scale / matrix_world.
    mw = getattr(obj, "matrix_world", None)
    if mw is not None and getattr(obj, "parent", None) is None:
        return _mat4_rows(mw)
    loc = _finite_vec3(getattr(obj, "location", (0.0, 0.0, 0.0)))
    scale = _finite_vec3(getattr(obj, "scale", (1.0, 1.0, 1.0)))
    rot = _finite_vec3(getattr(obj, "rotation_euler", (0.0, 0.0, 0.0)))
    if loc is None or scale is None or rot is None:
        return None
    if rot != (0.0, 0.0, 0.0):
        return None  # Stand-in without matrix_basis and nonzero rotation: fail closed.
    return (
        (scale[0], 0.0, 0.0, loc[0]),
        (0.0, scale[1], 0.0, loc[1]),
        (0.0, 0.0, scale[2], loc[2]),
        (0.0, 0.0, 0.0, 1.0),
    )


def world_matrix(obj, *, _seen=None):
    """Exact current 4x4 float64 world matrix of ``obj`` from RNA, or None if not statically provable.

    Computes from ``matrix_basis`` and the parent chain so uncommitted staged edits (e.g. ``transform``
    before ``view_layer.update()``) are reflected immediately. Fails closed on constraints, non-OBJECT
    parents, nonzero delta transforms, animation/drivers, non-finite values, or cycles.
    """
    if obj is None:
        return None
    seen = set() if _seen is None else _seen
    key = int(getattr(obj, "session_uid", 0)) or id(obj)
    if key in seen or len(seen) >= MAX_PARENT_DEPTH:
        return None
    seen = seen | {key}
    if len(getattr(obj, "constraints", ()) or ()) > 0:
        return None
    if getattr(obj, "rigid_body", None) is not None:
        return None
    if _has_animation(obj) or not _is_identity_deltas(obj):
        return None
    local = _local_basis_matrix(obj)
    if local is None:
        return None
    parent = getattr(obj, "parent", None)
    if parent is None:
        return local
    if getattr(obj, "parent_type", "OBJECT") != "OBJECT":
        return None
    if getattr(parent, "type", None) == "CURVE":
        parent_data = getattr(parent, "data", None)
        if parent_data is None or getattr(parent_data, "use_path", False):
            return None
    parent_world = world_matrix(parent, _seen=seen)
    if parent_world is None:
        return None
    mpi = getattr(obj, "matrix_parent_inverse", None)
    parent_inv = _mat4_identity() if mpi is None else _mat4_rows(mpi)
    if parent_inv is None:
        return None
    result = _mat4_mul(_mat4_mul(parent_world, parent_inv), local)
    if not all(math.isfinite(v) for row in result for v in row):
        return None
    return result


def _box_pad(low, high, rel=1e-4):
    """Pad an AABB outward slightly to absorb float64-vs-float32 rounding."""
    scale = max(1.0, max(abs(v) for v in (*low, *high)))
    eps = rel * scale
    return (
        (low[0] - eps, low[1] - eps, low[2] - eps),
        (high[0] + eps, high[1] + eps, high[2] + eps),
    )


def _transform_box(mat, box, *, pad=True):
    low, high = box
    xs, ys, zs = (low[0], high[0]), (low[1], high[1]), (low[2], high[2])
    out_lo = [math.inf, math.inf, math.inf]
    out_hi = [-math.inf, -math.inf, -math.inf]
    for x in xs:
        for y in ys:
            for z in zs:
                px, py, pz = _mat4_point(mat, (x, y, z))
                if not (math.isfinite(px) and math.isfinite(py) and math.isfinite(pz)):
                    return None
                if px < out_lo[0]:
                    out_lo[0] = px
                if px > out_hi[0]:
                    out_hi[0] = px
                if py < out_lo[1]:
                    out_lo[1] = py
                if py > out_hi[1]:
                    out_hi[1] = py
                if pz < out_lo[2]:
                    out_lo[2] = pz
                if pz > out_hi[2]:
                    out_hi[2] = pz
    result = (tuple(out_lo), tuple(out_hi))
    return _box_pad(*result) if pad else result


def _box_union(a, b):
    if a == EMPTY:
        return b
    if b == EMPTY:
        return a
    if a is None or b is None:
        return None
    return (
        (min(a[0][0], b[0][0]), min(a[0][1], b[0][1]), min(a[0][2], b[0][2])),
        (max(a[1][0], b[1][0]), max(a[1][1], b[1][1]), max(a[1][2], b[1][2])),
    )


def _box_grow(box, margin):
    low, high = box
    return (
        (low[0] - margin, low[1] - margin, low[2] - margin),
        (high[0] + margin, high[1] + margin, high[2] + margin),
    )


def _boxes_overlap(a, b, grow=0.0):
    return (
        a[0][0] <= b[1][0] + grow and a[1][0] >= b[0][0] - grow
        and a[0][1] <= b[1][1] + grow and a[1][1] >= b[0][1] - grow
        and a[0][2] <= b[1][2] + grow and a[1][2] >= b[0][2] - grow
    )


def _box_diag(box):
    low, high = box
    dx, dy, dz = high[0] - low[0], high[1] - low[1], high[2] - low[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


