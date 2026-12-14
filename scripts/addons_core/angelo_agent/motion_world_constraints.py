# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose-space equivariance checks for bone constraints under moving or sheared rig world transforms.

The control-rig work copy is unparented at the playhead's decomposed world transform (``motion_workspace.copy_rig``),
so its world matrix ``W_work`` freezes parent motion and drops shear. A bone constraint produces the same pose-space
solve on the work copy and the live rig iff its evaluation (including world-space ``interp_m4_m4m4`` when
``influence < 1``: ``constraint.cc:278, :774, :2457, :2862, :3076, :7370``) commutes with replacing ``W_work`` by
``W_live(t)``.

2.3.0 narrow carrier scope (``doc/angelo/ai_motion.rst``, "Stated limits (2.3.0)"): constrained control rigs admit
provably static 3x3 linear carriers (unsheared static or pure-translation ``OBJECT`` hierarchies, including static
non-uniform or mirrored scales) and refuse rotation- or scale-keyed/driven carriers cleanly without evaluating curves
on the main thread.
"""

import math
import re

# Constraints that always solve in world space regardless of owner_space / target_space.
ALWAYS_WORLD = frozenset({
    'IK', 'SPLINE_IK', 'DAMPED_TRACK', 'STRETCH_TO', 'CHILD_OF', 'ARMATURE', 'CLAMP_TO',
    'FOLLOW_PATH', 'SHRINKWRAP', 'PIVOT', 'FOLLOW_TRACK', 'CAMERA_SOLVER', 'OBJECT_SOLVER',
    'TRANSFORM_CACHE', 'GEOMETRY_ATTRIBUTE',
})
# Constraints that read target geometry (deforming meshes/curves/attributes change the solve even if object is static).
_GEOMETRY_TARGET_CONSTRAINTS = frozenset({'SHRINKWRAP', 'CLAMP_TO', 'FOLLOW_PATH', 'SPLINE_IK', 'GEOMETRY_ATTRIBUTE'})
# Constraints whose solve reads an external movie clip, scene camera, or Alembic cache unavailable in the work scene.
_EXTERNAL_TIME_CONSTRAINTS = frozenset({'FOLLOW_TRACK', 'OBJECT_SOLVER', 'CAMERA_SOLVER', 'TRANSFORM_CACHE'})
# Targeted constraints whose evaluate_constraint is a no-op when target is None (VALID_CONS_TARGET is false).
NEEDS_TARGET = frozenset({
    'COPY_LOCATION', 'COPY_ROTATION', 'COPY_SCALE', 'COPY_TRANSFORMS', 'DAMPED_TRACK', 'TRACK_TO',
    'LOCKED_TRACK', 'STRETCH_TO', 'CHILD_OF', 'FLOOR', 'LIMIT_DISTANCE', 'TRANSFORM',
})
_CHILDOF_AXES = tuple(f"use_{p}_{a}" for p in ("location", "rotation", "scale") for a in "xyz")
_COPY_LOC_AXES = ("use_x", "use_y", "use_z")
_COPY_LOC_OFFSET_INV = ("use_offset", "invert_x", "invert_y", "invert_z")
_COPY_ROT_PROPS = ("mix_mode", "use_x", "use_y", "use_z", "invert_x", "invert_y", "invert_z")
_LINEAR_CHAN = re.compile(r'^(delta_)?(rotation_quaternion|rotation_euler|rotation_axis_angle|scale)$|^rotation_mode$')


def targets(c):
    """(object, bone name) pairs a constraint reads: target (or Armature targets), pole, custom space, camera/depth."""
    out = ([(t.target, t.subtarget) for t in c.targets] if c.type == 'ARMATURE'
           else [(getattr(c, "target", None), getattr(c, "subtarget", ""))])
    if getattr(c, "pole_target", None) is not None:
        out.append((c.pole_target, getattr(c, "pole_subtarget", "")))
    if getattr(c, "space_object", None) is not None and (
            'CUSTOM' in (getattr(c, "owner_space", ""), getattr(c, "target_space", ""))
            or (c.type == 'SHRINKWRAP' and getattr(c, "project_axis_space", "") == 'CUSTOM')):
        out.append((c.space_object, getattr(c, "space_subtarget", "")))
    if c.type in ('FOLLOW_TRACK', 'OBJECT_SOLVER', 'CAMERA_SOLVER'):
        for field in ("camera", "depth_object", "object"):
            ref = getattr(c, field, None)
            if ref is not None and not isinstance(ref, str):
                out.append((ref, ""))
    return out


def external_ref(c, rig):
    """Whether ``c`` references any object outside ``rig`` (target, custom space, or external clip/cache)."""
    if c.type in _EXTERNAL_TIME_CONSTRAINTS:
        return True
    so = getattr(c, "space_object", None)
    return (so is not None and so is not rig) or any(t is not None and t is not rig for t, _ in targets(c))


def linear_animated_reason(chain, rig, replacing, playing_curves):
    """Actionable refusal reason if any object in ``chain`` has playing rotation/scale keys or active rotation/scale
    drivers (excluding ``rig``'s outgoing Action when ``replacing``), else None."""
    for obj in chain:
        own = not (replacing and obj is rig)
        ad = getattr(obj, "animation_data", None)
        if ad is None:
            continue
        if own and any(_LINEAR_CHAN.match(c.data_path) for c in playing_curves(obj)):
            return ("under rotation or scale animation on %s (keep rotation and scale unkeyed on the character and "
                    "its parents for the motion's frames, or animate a deform-only copy)" % obj.name)
        if any(not getattr(d, "mute", False) and _LINEAR_CHAN.match(d.data_path)
               for d in getattr(ad, "drivers", ())):
            return ("under driven rotation or scale on %s (keep rotation and scale fixed on the character and its "
                    "parents for the motion's frames, or animate a deform-only copy)" % obj.name)
    return None


def same_rig_equivariant(c, rig, is_warping, full_inf, keyed, rotates=True, neg_det=False, moving=True):
    """Whether a same-rig bone constraint in matching WORLD space (or ``ALWAYS_WORLD``) commutes with ``rig``'s world
    transform so staged and live pose-space solves match (``constraint.cc:278, :2457, :2862, :3076``).
    ``is_warping``, ``rotates``, and ``neg_det`` may be bools or lazy zero-arg callables."""
    warping = is_warping if callable(is_warping) else (lambda: bool(is_warping))
    rotating = rotates if callable(rotates) else (lambda: bool(rotates))
    has_neg_det = neg_det if callable(neg_det) else (lambda: bool(neg_det))
    kind = c.type
    if kind == 'COPY_TRANSFORMS':
        if (getattr(c, "mix_mode", "REPLACE") != 'REPLACE' or getattr(c, "remove_target_shear", False)
                or keyed(c, ("mix_mode", "remove_target_shear"))):
            return False
        return True if full_inf else not warping()
    if kind == 'COPY_LOCATION':
        axes = (getattr(c, "use_x", True), getattr(c, "use_y", True), getattr(c, "use_z", True))
        invs = (getattr(c, "invert_x", False), getattr(c, "invert_y", False), getattr(c, "invert_z", False))
        axes_keyed = keyed(c, _COPY_LOC_AXES)
        if not any(axes) and not axes_keyed:
            return True
        if (getattr(c, "use_offset", False) or keyed(c, _COPY_LOC_OFFSET_INV)
                or any((u or axes_keyed) and i for u, i in zip(axes, invs))):
            return False
        if all(axes) and not axes_keyed:
            return True
        return not rotating() and not warping()
    if kind == 'COPY_ROTATION':
        axes = (getattr(c, "use_x", True), getattr(c, "use_y", True), getattr(c, "use_z", True))
        invs = (getattr(c, "invert_x", False), getattr(c, "invert_y", False), getattr(c, "invert_z", False))
        return (getattr(c, "mix_mode", "REPLACE") == 'REPLACE' and all(axes) and not any(invs)
                and not keyed(c, _COPY_ROT_PROPS) and not warping())
    if kind == 'COPY_SCALE':
        return (not getattr(c, "use_offset", False)
                and abs(float(getattr(c, "power", 1.0)) - 1.0) <= 1e-6 and not keyed(c, ("use_offset", "power"))
                and not warping())
    if kind == 'CHILD_OF':
        # childof_evaluate (constraint.cc:1087,1171,7360) cancels W iff owner_space is non-world and target_space is WORLD.
        if (getattr(c, "owner_space", "") not in ('POSE', 'LOCAL', 'LOCAL_WITH_PARENT')
                or getattr(c, "target_space", "") != 'WORLD'):
            return False
        if keyed(c, _CHILDOF_AXES) or not all(getattr(c, n, True) for n in _CHILDOF_AXES):
            return False
        return True if full_inf else not warping()
    if kind == 'IK':
        if getattr(c, "target", None) is not None and getattr(c, "target_space", "WORLD") != 'WORLD':
            return False
        if getattr(getattr(rig, "pose", None), "ik_solver", "LEGACY") == 'ITASC':
            return False
        return True if full_inf else not warping()
    if kind == 'ARMATURE':
        if getattr(c, "owner_space", "WORLD") != 'WORLD':
            return False
        if getattr(c, "use_bone_envelopes", False) or keyed(c, ("use_bone_envelopes",)):
            return False
        if not (getattr(c, "use_deform_preserve_volume", False) or keyed(c, ("use_deform_preserve_volume",))):
            return True if full_inf else not warping()
        # Preserve Volume (Dual Quat skinning, constraint.cc:3076) commutes identically with unsheared static carriers
        # (including static mirrored scales) and translating positive-determinant carriers, but diverges under world
        # translation when det(L_0) < 0 and target bones carry non-uniform scale (mat4_to_dquat).
        return not warping() and (not moving or not has_neg_det())
    if kind in ('DAMPED_TRACK', 'STRETCH_TO', 'LOCKED_TRACK'):
        return not warping()
    if kind == 'TRACK_TO':
        return bool(getattr(c, "use_target_z", False)) and not keyed(c, ("use_target_z",)) and not warping()
    return False


def placed_outside(c, rig, moving, sheared, linear_reason, moves_fn, keyed, neg_det=False, deforms_fn=None):
    """Where a bone constraint's solve depends on a moving, sheared, or rotation/scale-animated world transform that
    the unparented work copy cannot reproduce (``constraint.cc:278, :774, :2457, :2862, :3076, :5017, :7370``), else
    None. Returns a phrase formatted after ``"<bone>'s <constraint> "``."""
    if c.type in _EXTERNAL_TIME_CONSTRAINTS:
        return "from an external clip or cache that the work scene doesn't play"
    non_static = linear_reason if callable(linear_reason) else (lambda: linear_reason)
    has_neg_det = neg_det if callable(neg_det) else (lambda: bool(neg_det))
    space_object = getattr(c, "space_object", None)
    outside_targets = [t for t, _ in targets(c) if t is not None and t is not rig]
    own_space = getattr(c, "owner_space", "")
    has_target = getattr(c, "target", None) is not None
    tar_space = getattr(c, "target_space", "") if has_target else own_space
    spaces = (own_space, tar_space) if has_target else (own_space,)
    if c.type == 'SHRINKWRAP':
        spaces = (*spaces, getattr(c, "project_axis_space", ""))
    if 'CUSTOM' in spaces and space_object is not None and space_object is not rig:
        if moving or moves_fn(space_object):
            return "in the space of %s, which moves" % space_object.name
        if sheared:
            return "in the space of %s under a sheared transform" % space_object.name
    always_world = c.type in ALWAYS_WORLD
    uses_world = always_world or 'WORLD' in spaces
    # External targets are never linked into work.scene, so moving/deforming targets diverge in ANY space!
    if outside_targets:
        target_moves = (deforms_fn if (deforms_fn is not None and c.type in _GEOMETRY_TARGET_CONSTRAINTS) else moves_fn)
        if any(target_moves(t) for t in outside_targets):
            return ("in world space while it moves" if uses_world
                    else "targeting %s, which moves or deforms" % outside_targets[0].name)
        if uses_world:
            if moving:
                return "in world space while it moves"
            if sheared:
                return "in world space under a sheared transform"
            return None
    full_inf = float(getattr(c, "influence", 1.0)) >= 1.0 - 1e-6 and not keyed(c, ("influence",))
    if not uses_world:
        # BKE_constraints_solve blends influence < 1 in world space via interp_m4_m4m4 (constraint.cc:7370).
        if not full_inf and c.type not in ('COPY_LOCATION', 'LIMIT_LOCATION'):
            if sheared:
                return "in world space under a sheared transform"
            return non_static()
        return None
    if not moving and not sheared:
        return None
    reason = "in world space under a sheared transform" if sheared and not moving else "in world space while it moves"
    if c.type == 'CHILD_OF':
        if own_space not in ('POSE', 'LOCAL', 'LOCAL_WITH_PARENT') or tar_space != 'WORLD':
            return reason
    elif c.type == 'ARMATURE':
        if own_space != 'WORLD':
            return reason
    elif c.type == 'IK':
        if has_target and tar_space != 'WORLD':
            return reason
    elif has_target and own_space != tar_space:
        return reason
    warping = lambda: sheared or bool(non_static())  # noqa: E731
    if same_rig_equivariant(c, rig, warping, full_inf, keyed, rotates=warping, neg_det=has_neg_det, moving=moving):
        return None
    if not sheared:
        why_lin = non_static()
        if why_lin and same_rig_equivariant(c, rig, False, full_inf, keyed, rotates=False, neg_det=has_neg_det,
                                            moving=moving):
            return why_lin
    return reason


def neg_det(matrix):
    """Whether a 3x3/4x4 world matrix has negative 3x3 determinant (mirrored / orientation-reversing)."""
    rows = [[float(v) for v in list(row)[:3]] for row in list(matrix)[:3]]
    det = (rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
           - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
           + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0]))
    return math.isfinite(det) and det < 0.0


def sheared(matrix):
    """Whether a 3x3/4x4 world matrix has non-finite entries or shear (non-orthogonal basis columns) that an
    unparented work copy's location/rotation/scale decomposition cannot reproduce."""
    rows = [[float(v) for v in list(row)[:3]] for row in list(matrix)[:3]]
    if any(not math.isfinite(v) for row in rows for v in row):
        return True
    cols = [[rows[r][c] for r in range(3)] for c in range(3)]
    norms = [math.sqrt(sum(v * v for v in col)) for col in cols]
    for i in range(3):
        for j in range(i + 1, 3):
            if norms[i] > 0.0 and norms[j] > 0.0:
                if abs(sum(a * b for a, b in zip(cols[i], cols[j]))) > 1e-5 * norms[i] * norms[j]:
                    return True
    return False


def spectral_norm_3x3(m):
    """Largest singular value of a finite real 3x3 matrix (pure-Python fallback); raises ValueError if non-finite."""
    if any(not math.isfinite(v) for row in m for v in row):
        raise ValueError("non-finite 3x3 transform matrix")
    a = [[sum(m[k][i] * m[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    a00, a01, a02, a11, a12, a22 = a[0][0], a[0][1], a[0][2], a[1][1], a[1][2], a[2][2]
    p1 = a01 * a01 + a02 * a02 + a12 * a12
    q = (a00 + a11 + a22) / 3.0
    b00, b11, b22 = a00 - q, a11 - q, a22 - q
    p = math.sqrt((b00 * b00 + b11 * b11 + b22 * b22 + 2.0 * p1) / 6.0)
    if p1 == 0.0 or p == 0.0:
        return math.sqrt(max(0.0, a00, a11, a22))
    inv = 1.0 / p
    c00, c01, c02, c11, c12, c22 = b00 * inv, a01 * inv, a02 * inv, b11 * inv, a12 * inv, b22 * inv
    det = c00 * (c11 * c22 - c12 * c12) - c01 * (c01 * c22 - c12 * c02) + c02 * (c01 * c12 - c11 * c02)
    out = math.sqrt(max(0.0, q + 2.0 * p * math.cos(math.acos(max(-1.0, min(1.0, det * 0.5))) / 3.0)))
    if not math.isfinite(out):
        raise ValueError("non-finite 3x3 transform matrix")
    return out


def largest(matrix):
    """Largest singular value of a finite real 3x3 matrix (NumPy SVD at runtime, pure-Python fallback)."""
    rows = [[float(v) for v in row] for row in matrix]
    if any(not math.isfinite(v) for row in rows for v in row):
        raise ValueError("non-finite 3x3 transform matrix")
    try:
        import numpy as np
        out = float(np.linalg.norm(np.array(rows), 2))
    except ImportError:
        return spectral_norm_3x3(rows)
    if not math.isfinite(out):
        raise ValueError("non-finite 3x3 transform matrix")
    return out


def curve_max_abs(curve, lo, hi):
    """(upper bound on ``|curve.evaluate(t)|`` for ``t in [lo, hi]``, proven): exact convex-hull bound (``proven=True``)
    for Bezier/Linear/Constant curves without active modifiers or baked samples; ``proven=False`` otherwise."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return 0.0, False
    v_lo, v_hi = float(curve.evaluate(lo)), float(curve.evaluate(hi))
    if not (math.isfinite(v_lo) and math.isfinite(v_hi)):
        return 0.0, False
    most = max(abs(v_lo), abs(v_hi))
    if any(not getattr(m, "mute", False) for m in getattr(curve, "modifiers", ())) or len(
            getattr(curve, "sampled_points", ())):
        return most, False
    points = getattr(curve, "keyframe_points", ())
    count = len(points)
    if not count:
        return most, True
    np = None
    if hasattr(points, "foreach_get"):
        try:
            import numpy as np
        except ImportError:
            np = None
    if np is not None:
        times = np.empty(2 * count)
        points.foreach_get("co", times)
        if not np.isfinite(times).all():
            return most, False
        times = times[0::2]
        order = np.argsort(times, kind="stable") if np.any(np.diff(times) < 0) else None
        if order is not None:
            times = times[order]
        pt = lambda i: points[int(order[i]) if order is not None else i]  # noqa: E731
        start = max(int(np.searchsorted(times, lo, side="right")) - 1, 0)
        stop = min(int(np.searchsorted(times, hi, side="left")), count - 1)
    else:
        raw_pts = list(points)
        if any(not (math.isfinite(float(p.co[0])) and math.isfinite(float(p.co[1]))) for p in raw_pts):
            return most, False
        ordered = sorted(raw_pts, key=lambda p: float(p.co[0]))
        times = [float(p.co[0]) for p in ordered]
        pt = lambda i: ordered[i]  # noqa: E731
        start, stop = 0, count - 1
    for i in range(start, stop + 1):
        val = float(pt(i).co[1])
        if not math.isfinite(val):
            return most, False
        if lo <= times[i] <= hi:
            most = max(most, abs(val))
    for i in range(start, stop):
        a, b = pt(i), pt(i + 1)
        ax, ay, bx, by = float(a.co[0]), float(a.co[1]), float(b.co[0]), float(b.co[1])
        if not (math.isfinite(ax) and math.isfinite(ay) and math.isfinite(bx) and math.isfinite(by)):
            return most, False
        if bx <= lo or ax >= hi:
            continue
        interp = getattr(a, "interpolation", 'LINEAR')
        if interp == 'BEZIER':
            hl = getattr(b, "handle_left", b.co)
            hr = getattr(a, "handle_right", a.co)
            vals = (float(hr[0]), float(hr[1]), float(hl[0]), float(hl[1]))
            if not all(math.isfinite(v) for v in vals):
                return most, False
            most = max(most, abs(ay), abs(vals[1]), abs(vals[3]), abs(by))
        elif interp in ('CONSTANT', 'LINEAR'):
            most = max(most, abs(ay), abs(by))
        else:
            return most, False
    return most, True


def subscripts(path):
    """(index of its closing ``]``, the name it subscripts) for each top-level ``[...]`` of an RNA path."""
    out, i, start = [], 0, 0
    while i < len(path):
        if path[i] == "[":
            end = _subscript_end(path, i + 1)
            if end < 0:
                break
            out.append((end, path[start:i].rstrip(".").rsplit(".", 1)[-1]))
            i = start = end + 1
            continue
        if path[i] == "." and not path.startswith("[", i + 1):   # ``constraints.[0]`` names the same member.
            start = i + 1
        i += 1
    return out


def _subscript_end(path, start):
    """Index of ``]`` closing the RNA subscript starting at ``start`` (quoted name with escapes, or number), or -1."""
    i = start
    if i < len(path) and path[i] == '"':
        i += 1
        while i < len(path) and path[i] != '"':
            i += 2 if path[i] == "\\" else 1
        i += 1
    while i < len(path) and path[i] != "]":
        i += 1
    return i if i < len(path) else -1


__all__ = (
    "ALWAYS_WORLD", "NEEDS_TARGET", "curve_max_abs", "external_ref", "largest",
    "linear_animated_reason", "neg_det", "placed_outside", "same_rig_equivariant", "sheared",
    "spectral_norm_3x3", "subscripts", "targets",
)
