# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy support-plane contact lock & contact-preserving static pose transfer (zero bpy).

Implements:
- **Support-Plane Contact Lock**: computes exact rigid root translation along ``plane_normal`` plus
  optional damped least-squares (Levenberg-Marquardt) 2-bone limb joint-angle refinement so both
  lowest contact clusters sit flush on the support plane ``n . x = d`` with zero bone stretching
  and zero penetration below the plane.
- **Contact-Preserving Static Pose Transfer**: conjugates source bone pose deltas into target
  bone rest frames (invariant to differing bone lengths/rolls), then runs damped least-squares
  hinge/ball-socket IK to preserve world/barycentric contact anchors with explicit residual metrics.
"""

import math

import numpy as np


def _rodrigues(axis, angle):
    """3x3 rotation matrix from unit axis and angle in radians."""
    ax = np.asarray(axis, dtype=np.float64)
    n = float(np.linalg.norm(ax))
    if n < 1e-12 or abs(angle) < 1e-12:
        return np.eye(3, dtype=np.float64)
    k = ax / n
    K = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]], dtype=np.float64)
    return np.eye(3) + math.sin(angle) * K + (1.0 - math.cos(angle)) * (K @ K)


def solve_support_plane_shift(skin_verts, plane_normal=(0.0, 0.0, 1.0), plane_offset=0.0, *,
                              contact_mask=None):
    """Compute exact rigid shift along ``plane_normal`` placing lowest skin contact flush on plane.

    Args:
        skin_verts: ``(V, 3)`` evaluated world-space skin vertices.
        plane_normal: Unit or non-zero 3D normal pointing into the free half-space.
        plane_offset: Plane equation ``n . x = plane_offset``.
        contact_mask: Optional ``(V,)`` boolean mask restricting contact candidates.
    Returns:
        Dict with ``shift_vec (3,)``, ``signed_min_before_m``, ``signed_min_after_m``,
        ``contact_vertex_count``, and ``contact_centroid``.
    """
    v = np.asarray(skin_verts, dtype=np.float64).reshape(-1, 3)
    n = np.asarray(plane_normal, dtype=np.float64).reshape(3)
    nn = float(np.linalg.norm(n))
    if nn < 1e-8:
        raise ValueError("plane_normal must be non-zero")
    n = n / nn
    pts = v[np.asarray(contact_mask, dtype=bool)] if (contact_mask is not None and np.any(contact_mask)) else v
    if len(pts) == 0:
        raise ValueError("No skin vertices available for support-plane lock")

    signed = pts @ n - float(plane_offset)
    # Use 0.5th percentile guard? No, exact min guarantees zero penetration below the support plane!
    min_d = float(np.min(signed))
    shift_vec = (-min_d) * n
    after = signed - min_d
    band = after <= 0.005  # Within 5 mm of contact plane.
    centroid = pts[band].mean(axis=0) + shift_vec if np.any(band) else (pts[int(np.argmin(signed))] + shift_vec)

    return {
        "shift_vec": shift_vec,
        "normal": n,
        "signed_min_before_m": min_d,
        "signed_min_after_m": float(np.min(after)),
        "contact_vertex_count": int(np.count_nonzero(band)),
        "contact_centroid": centroid,
    }


def solve_two_bone_chain_dls(root_pos, mid_pos, end_pos, target_pos, *,
                             max_iterations=12, damping=0.08, tolerance_m=5e-4):
    """Damped least-squares 2-bone rotational IK preserving exact bone lengths (zero stretching).

    Solves incremental 3D angular updates ``(d_omega_root, d_omega_mid)`` via ``J^T (J J^T + lam^2 I)^-1 e``
    using exact Rodrigues rotations around joint pivots so ``||mid - root||`` and ``||end - mid||``
    stay invariant to floating-point precision (~1e-12 m).
    Returns ``(R_root_delta, R_mid_delta, new_mid, new_end, residual_m, feasible)``.
    """
    r0 = np.asarray(root_pos, dtype=np.float64).copy()
    m0 = np.asarray(mid_pos, dtype=np.float64).copy()
    e0 = np.asarray(end_pos, dtype=np.float64).copy()
    tgt = np.asarray(target_pos, dtype=np.float64).copy()

    l1 = float(np.linalg.norm(m0 - r0))
    l2 = float(np.linalg.norm(e0 - m0))
    if l1 < 1e-6 or l2 < 1e-6:
        raise ValueError("Degenerate zero-length bone in 2-bone IK chain")

    dist_tgt = float(np.linalg.norm(tgt - r0))
    reachable = (abs(l1 - l2) - 1e-4) <= dist_tgt <= (l1 + l2 + 1e-4)

    R_root = np.eye(3, dtype=np.float64)
    R_mid = np.eye(3, dtype=np.float64)
    cur_m = m0.copy()
    cur_e = e0.copy()

    # Break straight-limb collinear singularity by adding a tiny pole bend when target is strictly closer than l1+l2.
    u1 = (m0 - r0) / l1
    u2 = (e0 - m0) / l2
    if float(np.linalg.norm(np.cross(u1, u2))) < 1e-4 and dist_tgt < (l1 + l2 - float(tolerance_m)):
        ref_ax = np.array([1.0, 0.0, 0.0]) if abs(float(u1[0])) < 0.85 else np.array([0.0, 1.0, 0.0])
        bend_ax = np.cross(u1, ref_ax)
        dR_seed = _rodrigues(bend_ax, 0.08)
        R_mid = dR_seed @ R_mid
        cur_e = cur_m + R_mid @ (e0 - m0)

    for _ in range(max(1, int(max_iterations))):
        err = tgt - cur_e
        en = float(np.linalg.norm(err))
        if en <= float(tolerance_m):
            break
        # Clamp per-step target delta for smooth Levenberg-Marquardt convergence.
        step_e = err * min(1.0, (0.35 * (l1 + l2)) / max(en, 1e-9))

        # 3x6 analytical rotational Jacobian: d(end)/d(omega_j) = e_axis x (end - pivot_j).
        v_r = cur_e - r0
        v_m = cur_e - cur_m
        J = np.zeros((3, 6), dtype=np.float64)
        for ax in range(3):
            basis = np.zeros(3)
            basis[ax] = 1.0
            J[:, ax] = np.cross(basis, v_r)
            J[:, 3 + ax] = np.cross(basis, v_m)

        A = J @ J.T + (float(damping) ** 2) * np.eye(3)
        dq = J.T @ np.linalg.solve(A, step_e)
        # Clamp step rotation per iteration to <= 25 deg for numerical stability.
        w_r = dq[:3]
        w_m = dq[3:]
        nr = float(np.linalg.norm(w_r))
        nm = float(np.linalg.norm(w_m))
        if nr > 0.44:
            w_r = w_r * (0.44 / nr)
        if nm > 0.44:
            w_m = w_m * (0.44 / nm)

        dR_r = _rodrigues(w_r, float(np.linalg.norm(w_r)))
        dR_m = _rodrigues(w_m, float(np.linalg.norm(w_m)))

        R_root = dR_r @ R_root
        R_mid = dR_m @ dR_r @ R_mid
        cur_m = r0 + R_root @ (m0 - r0)
        cur_e = cur_m + R_mid @ (e0 - m0)

    res_m = float(np.linalg.norm(tgt - cur_e))
    # Verify exact bone-length preservation invariant.
    len_err = max(abs(float(np.linalg.norm(cur_m - r0)) - l1), abs(float(np.linalg.norm(cur_e - cur_m)) - l2))
    feasible = bool(reachable and res_m <= max(float(tolerance_m) * 4.0, 5e-3))
    return {
        "R_root_delta": R_root,
        "R_mid_delta": R_mid,
        "R_mid_local_delta": R_root.T @ R_mid,
        "R_mid_rem_world": R_mid @ R_root.T,
        "new_mid": cur_m,
        "new_end": cur_e,
        "residual_m": res_m,
        "bone_length_error_m": len_err,
        "feasible": feasible,
    }


def conjugate_pose_rotation(R_src_rest, R_src_pose, R_dst_rest, *, D_parent=None):
    """Transfer a bone pose rotation between differently-rolled skeletons without compounding parent rotation.

    Computes world delta ``D = R_src_pose @ R_src_rest^T``; when ``D_parent`` is given (parent's world
    delta), isolates the child's incremental delta ``D_inc = D_parent^T @ D`` before conjugating into
    the target bone rest frame ``R_dst_local = R_dst_rest^T @ D_inc @ R_dst_rest``.
    """
    R_sr = np.asarray(R_src_rest, dtype=np.float64)
    R_sp = np.asarray(R_src_pose, dtype=np.float64)
    R_dr = np.asarray(R_dst_rest, dtype=np.float64)
    D_world = R_sp @ R_sr.T
    D_inc = (np.asarray(D_parent, dtype=np.float64).T @ D_world) if D_parent is not None else D_world
    R_local = R_dr.T @ D_inc @ R_dr
    # Project onto closest SO(3) via SVD to eliminate floating-point drift.
    U, _, Vt = np.linalg.svd(R_local)
    R_clean = U @ Vt
    if np.linalg.det(R_clean) < 0.0:
        U[:, -1] *= -1.0
        R_clean = U @ Vt
    return R_clean
