# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python math for Blender 5.3 OFFSET Action Layer deltas & precision tolerances (NO_NUMPY_OK).

Matches native ``animrig/intern/action_layers.cc`` OFFSET blend semantics:
- ``location``: ``l + v * w`` (default 0)
- ``rotation_quaternion``: ``l @ v^w`` (default identity ``(1, 0, 0, 0)``, shortest arc ``v.w >= 0``)
- ``rotation_euler``: ``l + v * w`` (default 0, computed from compatible target Euler)
- ``rotation_axis_angle``: ``l + v * w`` (default 0)
"""

import math

OWNER_PROP = "angelo_owned_offset_layers_v1"
MAX_ACTION_LAYERS = 32
DEFAULT_POS_TOL_M = 1e-4  # 0.1 mm near world origin


def quat_normalize(q):
    w, x, y, z = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if n <= 1e-15 or not math.isfinite(n):
        return (1.0, 0.0, 0.0, 0.0)
    inv = 1.0 / n
    return (w * inv, x * inv, y * inv, z * inv)


def quat_conj(q):
    return (float(q[0]), -float(q[1]), -float(q[2]), -float(q[3]))


def quat_mul(a, b):
    aw, ax, ay, az = float(a[0]), float(a[1]), float(a[2]), float(a[3])
    bw, bx, by, bz = float(b[0]), float(b[1]), float(b[2]), float(b[3])
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def quat_pow(q, exponent):
    """Raise unit quaternion ``q`` to real power ``exponent`` (matches native ``pow_qt_fl_normalized``)."""
    w, x, y, z = quat_normalize(q)
    v_norm = math.sqrt(x * x + y * y + z * z)
    if v_norm <= 1e-12:
        if w < 0.0:
            half_angle = math.pi * float(exponent)
            return quat_normalize((math.cos(half_angle), math.sin(half_angle), 0.0, 0.0))
        return (1.0, 0.0, 0.0, 0.0)
    half_angle = math.atan2(v_norm, w) * float(exponent)
    s = math.sin(half_angle) / v_norm
    return quat_normalize((math.cos(half_angle), x * s, y * s, z * s))


def quat_slerp(qa, qb, t):
    """Shortest-arc spherical linear interpolation between quaternions ``qa`` and ``qb``."""
    a = quat_normalize(qa)
    b = quat_normalize(qb)
    dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if dot < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        dot = -dot
    if dot > 0.999999:
        u = 1.0 - float(t)
        v = float(t)
        return quat_normalize((
            u * a[0] + v * b[0],
            u * a[1] + v * b[1],
            u * a[2] + v * b[2],
            u * a[3] + v * b[3],
        ))
    theta = math.acos(max(-1.0, min(1.0, dot)))
    sin_t = math.sin(theta)
    wa = math.sin((1.0 - float(t)) * theta) / sin_t
    wb = math.sin(float(t) * theta) / sin_t
    return quat_normalize((
        wa * a[0] + wb * b[0],
        wa * a[1] + wb * b[1],
        wa * a[2] + wb * b[2],
        wa * a[3] + wb * b[3],
    ))


def quat_angle_deg(qa, qb):
    """Exact geodesic angle in degrees between ``qa`` and ``qb`` via ``2*atan2(||v||, |w|)`` (no acos floor)."""
    rel = quat_mul(quat_conj(quat_normalize(qa)), quat_normalize(qb))
    v_norm = math.sqrt(rel[1] * rel[1] + rel[2] * rel[2] + rel[3] * rel[3])
    return math.degrees(2.0 * math.atan2(v_norm, abs(rel[0])))


def float32_ulp(value):
    """Return the float32 ULP spacing at ``abs(value)``."""
    mag = abs(float(value))
    if not math.isfinite(mag) or mag <= 0.0:
        return 0.0
    _mant, exp = math.frexp(mag)
    # float32 has 24 bits of significand precision (23 explicit + 1 implicit).
    return math.ldexp(1.0, exp - 24)


def position_tolerance_m(pos, base_tol_m=DEFAULT_POS_TOL_M):
    """Return ``max(base_tol_m, 8 * ulp_f32(max_coord))`` for world coordinates far from origin."""
    max_c = max(abs(float(pos[0])), abs(float(pos[1])), abs(float(pos[2])))
    return max(float(base_tol_m), 8.0 * float32_ulp(max_c))


def mat3_mul_vec(m3, v):
    return (
        m3[0][0] * v[0] + m3[0][1] * v[1] + m3[0][2] * v[2],
        m3[1][0] * v[0] + m3[1][1] * v[1] + m3[1][2] * v[2],
        m3[2][0] * v[0] + m3[2][1] * v[1] + m3[2][2] * v[2],
    )


def location_offset_from_world_delta(parent_inv_3x3, delta_world):
    """Compute local location offset ``L^-1 @ delta_world`` without large-number subtraction."""
    return mat3_mul_vec(parent_inv_3x3, delta_world)


def location_offset_delta(base_loc, target_loc):
    return (
        float(target_loc[0]) - float(base_loc[0]),
        float(target_loc[1]) - float(base_loc[1]),
        float(target_loc[2]) - float(base_loc[2]),
    )


def quaternion_offset_delta(base_q, target_q):
    """Return shortest-arc offset quaternion ``v = conj(l_hat) * t_hat`` with ``w >= 0``."""
    l_hat = quat_normalize(base_q)
    t_hat = quat_normalize(target_q)
    v = quat_normalize(quat_mul(quat_conj(l_hat), t_hat))
    if v[0] < 0.0:
        v = (-v[0], -v[1], -v[2], -v[3])
    return v


def compose_quaternion_offset(base_q, offset_q, influence=1.0):
    """Evaluate native OFFSET blend ``l_hat @ v^w`` for host verification."""
    return quat_normalize(quat_mul(quat_normalize(base_q), quat_pow(offset_q, influence)))


def unwrap_euler_compatible(base_euler, target_euler):
    """Adjust each angle of ``target_euler`` by multiples of ``2*pi`` to stay closest to ``base_euler``."""
    tau = 2.0 * math.pi
    out = []
    for b, t in zip(base_euler, target_euler):
        diff = (float(t) - float(b) + math.pi) % tau - math.pi
        out.append(float(b) + diff)
    return (out[0], out[1], out[2])


def euler_offset_delta(base_euler, target_euler_compatible):
    """Compute per-axis Euler offset ``t_compat - l`` (caller passes Euler compatible with ``base_euler``)."""
    return (
        float(target_euler_compatible[0]) - float(base_euler[0]),
        float(target_euler_compatible[1]) - float(base_euler[1]),
        float(target_euler_compatible[2]) - float(base_euler[2]),
    )


def axis_angle_offset_delta(base_aa, target_aa):
    """Compute elementwise axis-angle offset ``t - l`` (OFFSET layer default is 0)."""
    return (
        float(target_aa[0]) - float(base_aa[0]),
        float(target_aa[1]) - float(base_aa[1]),
        float(target_aa[2]) - float(base_aa[2]),
        float(target_aa[3]) - float(base_aa[3]),
    )


def offset_identity_for_path(data_path, axis):
    """Return the neutral (zero-effect) OFFSET layer value for ``data_path[axis]``."""
    if str(data_path).endswith("rotation_quaternion"):
        return 1.0 if int(axis) == 0 else 0.0
    if str(data_path).endswith("scale"):
        return 1.0
    return 0.0


def lerp_series_at_time(frames, values, t):
    """Linearly interpolate dense integer-frame ``(frames, values)`` at arbitrary float time ``t``."""
    n = len(frames)
    if n == 0:
        return 0.0
    tf = float(t)
    if tf <= float(frames[0]):
        return float(values[0])
    if tf >= float(frames[-1]):
        return float(values[-1])
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if float(frames[mid]) <= tf:
            lo = mid
        else:
            hi = mid
    f0, f1 = float(frames[lo]), float(frames[hi])
    span = f1 - f0
    if span <= 1e-12:
        return float(values[lo])
    u = (tf - f0) / span
    return float(values[lo]) + u * (float(values[hi]) - float(values[lo]))


def interpolate_quat_series_at_time(frames, quats, t):
    """Slerp dense quaternion series ``quats`` at arbitrary float time ``t``."""
    n = len(frames)
    if n == 0:
        return (1.0, 0.0, 0.0, 0.0)
    tf = float(t)
    if tf <= float(frames[0]):
        return quat_normalize(quats[0])
    if tf >= float(frames[-1]):
        return quat_normalize(quats[-1])
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if float(frames[mid]) <= tf:
            lo = mid
        else:
            hi = mid
    f0, f1 = float(frames[lo]), float(frames[hi])
    span = f1 - f0
    if span <= 1e-12:
        return quat_normalize(quats[lo])
    return quat_slerp(quats[lo], quats[hi], (tf - f0) / span)
