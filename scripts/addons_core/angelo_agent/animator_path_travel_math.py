# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python SO(3) travel-direction orientation frames and 3D Bezier handle projection math (no bpy, no numpy)."""

import math

from . import animator_tools_math as tmath
from .animator_path_ease_math import _AXIS_VECTORS, validate_axis_pair


def _mat3_transpose(m):
    return (
        (m[0][0], m[1][0], m[2][0]),
        (m[0][1], m[1][1], m[2][1]),
        (m[0][2], m[1][2], m[2][2]),
    )


def _mat3_mul(a, b):
    return tuple(
        tuple(sum(a[r][k] * b[k][c] for k in range(3)) for c in range(3))
        for r in range(3)
    )


def _rot_axis_angle_mat3(axis, angle_rad):
    ax = tmath._v_norm(axis, fallback=(0.0, 1.0, 0.0))
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    t = 1.0 - c
    x, y, z = ax
    return (
        (t * x * x + c, t * x * y - s * z, t * x * z + s * y),
        (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
        (t * x * z - s * y, t * y * z + s * x, t * z * z + c),
    )


def _local_axis_basis(forward_axis="+Y", up_axis="+Z"):
    """Build right-handed local basis matrix whose columns are (local_right, local_forward, local_up)."""
    fwd_k, up_k = validate_axis_pair(forward_axis, up_axis)
    lf = _AXIS_VECTORS[fwd_k]
    lu = _AXIS_VECTORS[up_k]
    lr = tmath._v_norm(tmath._v_cross(lf, lu))
    lu_ortho = tmath._v_norm(tmath._v_cross(lr, lf))
    return (
        (lr[0], lf[0], lu_ortho[0]),
        (lr[1], lf[1], lu_ortho[1]),
        (lr[2], lf[2], lu_ortho[2]),
    )


def _least_aligned_axis(vec):
    """Pick the canonical world axis least aligned with ``vec`` so cross products never degenerate."""
    best_ax = (1.0, 0.0, 0.0)
    best_abs = 2.0
    for ax in ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)):
        d = abs(tmath._v_dot(vec, ax))
        if d < best_abs:
            best_abs = d
            best_ax = ax
    return best_ax


def _build_orthonormal_travel_frame(fwd, world_up, *, full_3d=False, prev_right=None, prev_fwd=None):
    """Build guaranteed orthonormal right-handed ``(right, forward, up)`` with ``det=+1`` and no U-turn flip."""
    f = tmath._v_norm(fwd, fallback=(0.0, 1.0, 0.0))
    w_up_ref = tmath._v_norm(world_up, fallback=(0.0, 0.0, 1.0))

    if not full_3d:
        # Upright yaw-only: keep world_up fixed; never flip upside down on reversals or U-turns.
        raw_r = tmath._v_cross(f, w_up_ref)
        if tmath._v_len(raw_r) < 1e-6:
            ref = _least_aligned_axis(f)
            raw_r = tmath._v_cross(f, ref)
        r = tmath._v_norm(raw_r)
        u = tmath._v_norm(tmath._v_cross(r, f))
        return r, f, u

    # Full 3D: smooth parallel transport when continuing forward; upright rebuild across abrupt reversals.
    if prev_right is not None and prev_fwd is not None and tmath._v_dot(f, prev_fwd) > 0.0:
        # Project prev_right perpendicular to new forward for minimum twist (Bishop / parallel transport).
        proj_r = tmath._v_sub(prev_right, tmath._v_scale(f, tmath._v_dot(prev_right, f)))
        if tmath._v_len(proj_r) >= 1e-5:
            r = tmath._v_norm(proj_r)
            # Gently pull up toward world_up when away from vertical singularity so camera/bird stays level.
            raw_upright_r = tmath._v_cross(f, w_up_ref)
            if tmath._v_len(raw_upright_r) >= 0.15:
                u_r = tmath._v_norm(raw_upright_r)
                if tmath._v_dot(u_r, r) > 0.2:
                    r = u_r
            u = tmath._v_norm(tmath._v_cross(r, f))
            return r, f, u

    raw_r = tmath._v_cross(f, w_up_ref)
    if tmath._v_len(raw_r) < 1e-5:
        ref = _least_aligned_axis(f)
        raw_r = tmath._v_cross(f, ref)
    r = tmath._v_norm(raw_r)
    u = tmath._v_norm(tmath._v_cross(r, f))
    return r, f, u


def compute_travel_orientations_detailed(
    positions,
    *,
    forward_axis="+Y",
    up_axis="+Z",
    world_up=(0.0, 0.0, 1.0),
    full_3d=False,
    bank_strength=0.0,
    smoothing=1,
    fps=24.0,
    unit_scale=1.0,
    min_speed_mps=0.05,
    min_speed=None,
    allow_stationary=False,
):
    """Compute orthonormal world-space 3x3 rotation matrices aligning ``forward_axis`` with travel velocity.

    Separates local ``up_axis`` from ``world_up`` (default Blender ``+Z``), prevents U-turn roll flips,
    computes FPS-independent inward turn banking, holds heading cleanly across stationary pauses, and returns
    structured diagnostics for agents and UI feedback.
    """
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in (positions or ())]
    n = len(pts)
    local_basis_t = _mat3_transpose(_local_axis_basis(forward_axis, up_axis))
    if n == 0:
        return {"mats": [], "stationary_frames": 0, "heading_reversals": 0, "max_bank_deg": 0.0}

    w_up_vec = tmath._v_norm(world_up, fallback=(0.0, 0.0, 1.0))
    fps_val = max(1e-3, float(fps or 24.0))
    scale_m = max(1e-9, float(unit_scale if unit_scale is not None else 1.0))

    raw_vel = []
    vel_mps = []
    for i in range(n):
        if n == 1:
            v = (0.0, 0.0, 0.0)
            df = 1.0
        elif i == 0:
            v = tmath._v_sub(pts[1], pts[0])
            df = 1.0
        elif i == n - 1:
            v = tmath._v_sub(pts[-1], pts[-2])
            df = 1.0
        else:
            v = tmath._v_sub(pts[i + 1], pts[i - 1])
            df = 2.0
        if not full_3d:
            proj = tmath._v_dot(v, w_up_vec)
            v = tmath._v_sub(v, tmath._v_scale(w_up_vec, proj))
        raw_vel.append(v)
        vel_mps.append(tmath._v_len(v) * scale_m * fps_val / df)

    if min_speed is not None:
        # Backward-compatible Blender-unit threshold for callers specifying explicit min_speed.
        moving = [tmath._v_len(v) >= max(1e-7, float(min_speed)) for v in raw_vel]
    else:
        speed_thr = max(1e-5, float(min_speed_mps))
        moving = [s >= speed_thr for s in vel_mps]

    stationary_frames = sum(1 for m in moving if not m)
    if stationary_frames == n:
        if not allow_stationary:
            raise ValueError("No travel motion detected in the selected frame range")
        fallback_fwd = _AXIS_VECTORS["+Y"] if abs(w_up_vec[1]) < 0.9 else _AXIS_VECTORS["+X"]
        r0, f0, u0 = _build_orthonormal_travel_frame(fallback_fwd, w_up_vec, full_3d=full_3d)
        wf = ((r0[0], f0[0], u0[0]), (r0[1], f0[1], u0[1]), (r0[2], f0[2], u0[2]))
        mat0 = _mat3_mul(wf, local_basis_t)
        return {
            "mats": [mat0] * n, "stationary_frames": n, "heading_reversals": 0, "max_bank_deg": 0.0,
        }

    # Smooth tangents ONLY across moving samples so stationary holds stay crisp and never smear.
    rad = max(0, min(6, int(smoothing)))
    unit_tans = [None] * n
    for i in range(n):
        if not moving[i]:
            continue
        if rad > 0 and n >= 3:
            w0, w1 = max(0, i - rad), min(n - 1, i + rad)
            sx = sy = sz = 0.0
            for j in range(w0, w1 + 1):
                if moving[j]:
                    sx += raw_vel[j][0]
                    sy += raw_vel[j][1]
                    sz += raw_vel[j][2]
            cand = (sx, sy, sz)
            if tmath._v_len(cand) > 1e-9:
                unit_tans[i] = tmath._v_norm(cand)
                continue
        unit_tans[i] = tmath._v_norm(raw_vel[i])

    # Hold heading across stationary pauses: forward-fill then backward-fill.
    last_valid = None
    for i in range(n):
        if unit_tans[i] is not None:
            last_valid = unit_tans[i]
        elif last_valid is not None:
            unit_tans[i] = last_valid
    next_valid = None
    for i in range(n - 1, -1, -1):
        if unit_tans[i] is not None:
            next_valid = unit_tans[i]
        elif next_valid is not None:
            unit_tans[i] = next_valid

    # Build orthonormal world frames and detect abrupt heading reversals.
    frames = []
    prev_right = None
    prev_fwd = None
    reversals = 0
    for i in range(n):
        if prev_fwd is not None and tmath._v_dot(unit_tans[i], prev_fwd) < -0.5:
            reversals += 1
        w_right, w_fwd, w_up = _build_orthonormal_travel_frame(
            unit_tans[i], w_up_vec, full_3d=full_3d, prev_right=prev_right, prev_fwd=prev_fwd,
        )
        frames.append((w_right, w_fwd, w_up))
        prev_right = w_right
        prev_fwd = w_fwd

    # Compute FPS-independent inward turn banking (central-difference angular velocity, smoothed).
    bank_s = float(bank_strength or 0.0)
    raw_banks = [0.0] * n
    if abs(bank_s) > 1e-6 and n >= 2:
        for i in range(n):
            i0 = max(0, i - 1)
            i1 = min(n - 1, i + 1)
            span_f = max(1.0, float(i1 - i0))
            f0 = frames[i0][1]
            f1 = frames[i1][1]
            up_i = frames[i][2]
            cross_v = tmath._v_cross(f0, f1)
            sin_a = tmath._v_dot(cross_v, up_i)
            cos_a = tmath._v_dot(f0, f1)
            dtheta = math.atan2(sin_a, cos_a)
            yaw_rate = dtheta * fps_val / span_f  # rad/s (+ = turning left around +up)
            # Negative roll around +forward tilts +up toward -right (INTO a left turn).
            raw_banks[i] = max(-1.05, min(1.05, -yaw_rate * 0.25 * bank_s))

        if n >= 3:
            smoothed_banks = [raw_banks[0]]
            for i in range(1, n - 1):
                smoothed_banks.append(0.25 * raw_banks[i - 1] + 0.5 * raw_banks[i] + 0.25 * raw_banks[i + 1])
            smoothed_banks.append(raw_banks[-1])
            raw_banks = smoothed_banks

    mats = []
    max_bank_rad = 0.0
    for i in range(n):
        w_right, w_fwd, w_up = frames[i]
        world_frame = (
            (w_right[0], w_fwd[0], w_up[0]),
            (w_right[1], w_fwd[1], w_up[1]),
            (w_right[2], w_fwd[2], w_up[2]),
        )
        b_rad = raw_banks[i]
        if abs(b_rad) > 1e-6:
            max_bank_rad = max(max_bank_rad, abs(b_rad))
            world_frame = _mat3_mul(_rot_axis_angle_mat3(w_fwd, b_rad), world_frame)
        # R maps local axes -> world frame: R @ local_basis = world_frame  =>  R = world_frame @ local_basis^T
        mats.append(_mat3_mul(world_frame, local_basis_t))

    return {
        "mats": mats,
        "stationary_frames": stationary_frames,
        "heading_reversals": reversals,
        "max_bank_deg": round(math.degrees(max_bank_rad), 2),
    }


def compute_travel_orientations(
    positions,
    *,
    forward_axis="+Y",
    up_axis="+Z",
    world_up=(0.0, 0.0, 1.0),
    full_3d=False,
    bank_strength=0.0,
    smoothing=1,
    fps=24.0,
    unit_scale=1.0,
    min_speed_mps=0.05,
    min_speed=None,
    allow_stationary=False,
):
    """Compute world-space 3x3 rotation matrices aligning ``forward_axis`` with travel velocity."""
    return compute_travel_orientations_detailed(
        positions,
        forward_axis=forward_axis,
        up_axis=up_axis,
        world_up=world_up,
        full_3d=full_3d,
        bank_strength=bank_strength,
        smoothing=smoothing,
        fps=fps,
        unit_scale=unit_scale,
        min_speed_mps=min_speed_mps,
        min_speed=min_speed,
        allow_stationary=allow_stationary,
    )["mats"]


# --- 3D Bezier Handle Projection Helpers ---

def _mat3_inv(m):
    """Invert a 3x3 matrix using scale-relative singularity detection (raises ValueError if singular)."""
    a, b, c = float(m[0][0]), float(m[0][1]), float(m[0][2])
    d, e, f = float(m[1][0]), float(m[1][1]), float(m[1][2])
    g, h, i = float(m[2][0]), float(m[2][1]), float(m[2][2])
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    frob2 = a * a + b * b + c * c + d * d + e * e + f * f + g * g + h * h + i * i
    scale3 = (frob2 / 3.0) ** 1.5 if frob2 > 0.0 else 0.0
    if scale3 <= 1e-36 or abs(det) < 1e-12 * scale3:
        raise ValueError("Transform basis matrix is singular (zero scale) and cannot be inverted")
    inv_d = 1.0 / det
    return (
        ((e * i - f * h) * inv_d, (c * h - b * i) * inv_d, (b * f - c * e) * inv_d),
        ((f * g - d * i) * inv_d, (a * i - c * g) * inv_d, (c * d - a * f) * inv_d),
        ((d * h - e * g) * inv_d, (b * g - a * h) * inv_d, (a * e - b * d) * inv_d),
    )


def project_bezier_handle_world(knot_local, handle_local, local_to_world_3x3, knot_world):
    """Map an F-Curve Bezier handle value vector ``(hx, hy, hz)`` to its 3D world-space handle position."""
    rel_local = tmath._v_sub(handle_local, knot_local)
    rel_world = tmath._mat3_mul_vec(local_to_world_3x3, rel_local)
    return tmath._v_add(knot_world, rel_world)


def world_delta_to_local_3d(delta_world, local_to_world_3x3):
    """Convert a 3D world-space drag delta into the F-Curve's local location coordinate space."""
    return tmath._mat3_mul_vec(_mat3_inv(local_to_world_3x3), delta_world)
