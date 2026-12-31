# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-source coordinate conversions for VRM 1.0, VRM 0.x, VRMA, and Blender (NO_NUMPY_OK).

Canonical storage convention for all authored VRM vectors on ``Armature.angelo_vrm``
(``collider.offset``, ``collider.tail``, ``first_person_offset``, ``gravity_dir``):

* **Canonical VRM 1.0 world-oriented meters**: ``+X`` character-left, ``+Y`` up, ``+Z`` character-forward.

Every subsystem — VRM 1.0/0.x import, viewport gizmo overlay, live VTuber SpringBone preview,
deterministic SpringBone bake, and VRM 1.0/0.x/VRMA export — consumes the exact reversible
conversions below so collider geometry, gravity, and eye offsets never diverge across views.
"""

from __future__ import annotations

import math

from .vrm_math import mat3_inv


def vrm1_vec_to_blender(vec, *, facing_plus_y=False):
    """Convert canonical VRM 1.0 ``(x, y, z)`` (+X left, +Y up, +Z fwd) into Blender armature-local Z-up."""
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    if facing_plus_y:
        return (-x, z, y)
    return (x, -z, y)


def blender_vec_to_vrm1(vec, *, facing_plus_y=False):
    """Exact inverse of :func:`vrm1_vec_to_blender`: Blender armature-local Z-up -> canonical VRM 1.0."""
    bx, by, bz = float(vec[0]), float(vec[1]), float(vec[2])
    if facing_plus_y:
        return (-bx, bz, by)
    return (bx, bz, -by)


def vrm0_vec_to_vrm1(vec):
    """Convert VRM 0.x Unity-LH vector (-X left, +Y up, +Z fwd) <-> canonical VRM 1.0 (+X left, +Y up, +Z fwd)."""
    return (-float(vec[0]), float(vec[1]), float(vec[2]))


vrm1_vec_to_vrm0 = vrm0_vec_to_vrm1


def gltf_node_local_to_vrm1(vec, node_idx, world_mats, *, is_vrm0=False):
    """Convert an imported glTF node-local vector into canonical VRM 1.0 world-oriented meters."""
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    if node_idx is not None and 0 <= node_idx < len(world_mats):
        w = world_mats[node_idx]
        wx = w[0][0] * x + w[0][1] * y + w[0][2] * z
        wy = w[1][0] * x + w[1][1] * y + w[1][2] * z
        wz = w[2][0] * x + w[2][1] * y + w[2][2] * z
    else:
        wx, wy, wz = x, y, z
    if is_vrm0:
        return [-wx, wy, wz]
    return [wx, wy, wz]


def vrm1_vec_to_gltf_node_local(vec, node_idx, world_mats, *, is_vrm0=False):
    """Exact inverse of :func:`gltf_node_local_to_vrm1`: canonical VRM 1.0 -> glTF node-local."""
    x, y, z = (-float(vec[0]), float(vec[1]), float(vec[2])) if is_vrm0 else (
        float(vec[0]), float(vec[1]), float(vec[2])
    )
    if node_idx is None or not (0 <= node_idx < len(world_mats)):
        return [x, y, z]
    w = world_mats[node_idx]
    lin = [[w[r][c] for c in range(3)] for r in range(3)]
    inv = mat3_inv(lin)
    return [
        inv[0][0] * x + inv[0][1] * y + inv[0][2] * z,
        inv[1][0] * x + inv[1][1] * y + inv[1][2] * z,
        inv[2][0] * x + inv[2][1] * y + inv[2][2] * z,
    ]


def parse_collider_groups(raw):
    """Split a comma-separated collider group field into a deduplicated ordered tuple of non-empty names."""
    out = []
    seen = set()
    if isinstance(raw, (list, tuple, set)):
        items = raw
    else:
        items = str(raw or "").split(",")
    for item in items:
        name = str(item).strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return tuple(out)


def _norm3(v):
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n < 1e-12:
        return (0.0, 0.0, 0.0), 0.0
    return (v[0] / n, v[1] / n, v[2] / n), n


def _cross3(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot3(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _mat3_mul(a, b):
    return [
        [a[r][0] * b[0][c] + a[r][1] * b[1][c] + a[r][2] * b[2][c] for c in range(3)]
        for r in range(3)
    ]


def _mat3_vec(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def infer_armature_local_basis(armature, humanoid=None):
    """Return orthonormal 3x3 ``C`` mapping canonical VRM 1.0 ``(x_left, y_up, z_fwd)`` -> armature-local space.

    Handles standard ``-Y``-facing rigs, ``+Y``-facing imported VRM 0.x rigs, arbitrary yaw rotations,
    and Mixamo/FBX rigs whose armature object carries a ``90 deg X`` rotation and ``0.01`` scale
    (where armature-local up is ``+Y`` instead of ``+Z``).
    """
    bones = getattr(getattr(armature, "data", None), "bones", None)
    if not bones:
        return ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0))

    hmap = dict(humanoid or {})
    if not hmap and hasattr(armature.data, "angelo_vrm"):
        cfg_h = armature.data.angelo_vrm.humanoid
        for k in ("hips", "spine", "chest", "head", "leftUpperArm", "rightUpperArm",
                  "leftUpperLeg", "rightUpperLeg", "leftFoot", "leftToes", "rightFoot", "rightToes",
                  "leftEye", "rightEye", "jaw"):
            val = getattr(cfg_h, k, "")
            if val:
                hmap[k] = val

    def _head(slot):
        bn = hmap.get(slot)
        if bn and bn in bones:
            h = bones[bn].head_local
            return (float(h.x), float(h.y), float(h.z))
        return None

    def _tail(slot):
        bn = hmap.get(slot)
        if bn and bn in bones:
            t = bones[bn].tail_local
            return (float(t.x), float(t.y), float(t.z))
        return None

    # 1. Up vector in armature-local space: hips -> head (fallback world +Z mapped into armature-local).
    up = None
    p_hips, p_head = _head("hips"), _head("head")
    if p_hips is not None and p_head is not None:
        up, n = _norm3((p_head[0] - p_hips[0], p_head[1] - p_hips[1], p_head[2] - p_hips[2]))
        if n < 1e-4:
            up = None
    if up is None:
        try:
            from mathutils import Vector
            inv_r = armature.matrix_world.to_3x3().inverted().normalized()
            v = inv_r @ Vector((0.0, 0.0, 1.0))
            up, n = _norm3((float(v.x), float(v.y), float(v.z)))
            if n < 1e-4:
                up = (0.0, 0.0, 1.0)
        except Exception:
            up = (0.0, 0.0, 1.0)

    # 2. Left vector in armature-local space: rightUpperArm -> leftUpperArm (fallback rightUpperLeg -> leftUpperLeg).
    left = None
    for l_slot, r_slot in (("leftUpperArm", "rightUpperArm"), ("leftUpperLeg", "rightUpperLeg")):
        pl, pr = _head(l_slot), _head(r_slot)
        if pl is not None and pr is not None:
            cand = (pl[0] - pr[0], pl[1] - pr[1], pl[2] - pr[2])
            # Orthogonalize against up.
            d = _dot3(cand, up)
            cand = (cand[0] - up[0] * d, cand[1] - up[1] * d, cand[2] - up[2] * d)
            left, n = _norm3(cand)
            if n > 1e-4:
                break
            left = None

    # 3. Forward vector: right-handed cross(left, up) = +Z forward in VRM 1.0 (+X left x +Y up = +Z fwd).
    # Verify sign against toes / eyes / jaw if available; if no left pair, infer forward from feet/eyes.
    fwd_hint = None
    for a_slot, b_slot in (("leftFoot", "leftToes"), ("rightFoot", "rightToes"), ("head", "leftEye"), ("head", "jaw")):
        pa, pb = _head(a_slot), _head(b_slot)
        if pa is not None and pb is not None:
            cand = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
            d = _dot3(cand, up)
            cand = (cand[0] - up[0] * d, cand[1] - up[1] * d, cand[2] - up[2] * d)
            fh, n = _norm3(cand)
            if n > 1e-4:
                fwd_hint = fh
                break
    if fwd_hint is None:
        pf, tf = _head("leftFoot"), _tail("leftFoot")
        if pf is not None and tf is not None:
            cand = (tf[0] - pf[0], tf[1] - pf[1], tf[2] - pf[2])
            d = _dot3(cand, up)
            cand = (cand[0] - up[0] * d, cand[1] - up[1] * d, cand[2] - up[2] * d)
            fh, n = _norm3(cand)
            if n > 1e-4:
                fwd_hint = fh

    if left is not None:
        # In VRM 1.0: X=left, Y=up, Z=forward => X x Y = Z (right-handed, det=+1).
        fwd, _ = _norm3(_cross3(left, up))
        # Re-orthogonalize left = up x fwd so det = +1.
        left, _ = _norm3(_cross3(up, fwd))
    elif fwd_hint is not None:
        fwd = fwd_hint
        left, _ = _norm3(_cross3(up, fwd))
    else:
        # Standard Blender fallback: up=(0,0,1), fwd=(0,-1,0), left=(1,0,0).
        ref_fwd = (0.0, -1.0, 0.0) if abs(up[1]) < 0.9 else (0.0, 0.0, 1.0)
        d = _dot3(ref_fwd, up)
        fwd, _ = _norm3((ref_fwd[0] - up[0] * d, ref_fwd[1] - up[1] * d, ref_fwd[2] - up[2] * d))
        left, _ = _norm3(_cross3(up, fwd))

    # Columns of C are (left, up, fwd): C @ (gx, gy, gz) = gx*left + gy*up + gz*fwd.
    return (
        (left[0], up[0], fwd[0]),
        (left[1], up[1], fwd[1]),
        (left[2], up[2], fwd[2]),
    )


def armature_facing_plus_y_local(armature, humanoid=None):
    """Return True if ``armature``'s character forward points toward armature-local ``+Y``."""
    c_mat = infer_armature_local_basis(armature, humanoid=humanoid)
    # Column 2 is forward in armature-local space.
    return float(c_mat[1][2]) > 0.35


def armature_mean_world_scale(armature):
    """Return positive mean absolute world scale of ``armature`` (1.0 when unit scaled)."""
    try:
        s = armature.matrix_world.to_scale()
        val = (abs(float(s.x)) + abs(float(s.y)) + abs(float(s.z))) / 3.0
        return val if val > 1e-6 else 1.0
    except Exception:
        return 1.0


def vrm1_point_world(armature, bone_name, vrm1_offset, *, basis_local=None, posed=True):
    """Map a canonical VRM 1.0 meter offset attached to ``bone_name`` into Blender world space.

    Applies armature object rotation and non-unit scale (e.g. Mixamo ``0.01``) exactly once,
    respects ``-Y`` / ``+Y`` / arbitrary yaw rigs, and preserves bone pose delta without letting
    arbitrary Blender bone roll rotate the collider off-axis.
    """
    from mathutils import Vector

    c_mat = basis_local if basis_local is not None else infer_armature_local_basis(armature)
    mw = armature.matrix_world
    mean_s = armature_mean_world_scale(armature)
    inv_s = 1.0 / mean_s

    off_local_m = _mat3_vec(c_mat, (float(vrm1_offset[0]), float(vrm1_offset[1]), float(vrm1_offset[2])))
    v_local = Vector((off_local_m[0] * inv_s, off_local_m[1] * inv_s, off_local_m[2] * inv_s))

    bones = getattr(getattr(armature, "data", None), "bones", None)
    bone = bones.get(bone_name) if (bones is not None and bone_name) else None
    pb = armature.pose.bones.get(bone_name) if (posed and bone_name and getattr(armature, "pose", None) is not None) else None

    if bone is not None and pb is not None:
        # Pure orthonormal delta rotation from rest to pose in armature-local space.
        delta_rot = (pb.matrix.to_3x3().normalized() @ bone.matrix_local.to_3x3().normalized().inverted())
        return tuple(mw @ (pb.head + delta_rot @ v_local))
    if bone is not None:
        return tuple(mw @ (bone.head_local + v_local))
    return tuple(mw @ v_local)


def collider_world_geometry(armature, bone_name, shape, offset_vrm1, tail_vrm1, radius_m, *, basis_local=None, posed=True):
    """Return ``(head_world_xyz, tail_world_xyz, radius_world_m)`` in Blender world meters."""
    c_mat = basis_local if basis_local is not None else infer_armature_local_basis(armature)
    h_w = vrm1_point_world(armature, bone_name, offset_vrm1, basis_local=c_mat, posed=posed)
    if str(shape or "sphere") == "capsule":
        t_w = vrm1_point_world(armature, bone_name, tail_vrm1, basis_local=c_mat, posed=posed)
    else:
        t_w = h_w
    return h_w, t_w, max(1e-5, float(radius_m))


def gravity_world_dir(armature, gravity_vrm1, *, basis_local=None):
    """Convert canonical VRM 1.0 gravity direction into unit Blender world-space direction."""
    from mathutils import Vector

    c_mat = basis_local if basis_local is not None else infer_armature_local_basis(armature)
    g_local = _mat3_vec(c_mat, (float(gravity_vrm1[0]), float(gravity_vrm1[1]), float(gravity_vrm1[2])))
    mw_r = armature.matrix_world.to_3x3().normalized()
    v_w = mw_r @ Vector(g_local)
    ln = v_w.length
    if ln < 1e-8:
        return (0.0, 0.0, -1.0)
    return (float(v_w.x / ln), float(v_w.y / ln), float(v_w.z / ln))
