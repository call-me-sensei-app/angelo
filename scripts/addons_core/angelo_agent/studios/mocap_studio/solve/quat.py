# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized float64 quaternion (wxyz) math, double-cover continuity, tangent log/exp and SLERP."""

from __future__ import annotations

import numpy as np


def q_normalize(q: np.ndarray) -> np.ndarray:
    """Normalize quaternion array ``(..., 4)`` in wxyz order, replacing degenerate zeros with identity."""
    arr = np.asarray(q, dtype=np.float64)
    n = np.linalg.norm(arr, axis=-1, keepdims=True)
    safe = np.where(n > 1e-12, n, 1.0)
    out = arr / safe
    bad = (n[..., 0] <= 1e-12) | ~np.all(np.isfinite(out), axis=-1)
    if np.any(bad):
        out = out.copy()
        out[bad] = (1.0, 0.0, 0.0, 0.0)
    return out


def q_conj(q: np.ndarray) -> np.ndarray:
    arr = np.asarray(q, dtype=np.float64)
    out = arr.copy()
    out[..., 1:] = -out[..., 1:]
    return out


def q_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    aw, ax, ay, az = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    bw, bx, by, bz = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack((
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ), axis=-1)


def q_rotate_vec(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate 3-vectors ``v`` ``(..., 3)`` by unit quaternions ``q`` ``(..., 4)`` (wxyz)."""
    q = q_normalize(q)
    v = np.asarray(v, dtype=np.float64)
    w = q[..., :1]
    u = q[..., 1:]
    t = 2.0 * np.cross(u, v)
    return v + w * t + np.cross(u, t)


def ensure_continuity(quats: np.ndarray) -> np.ndarray:
    """Enforce quaternion double-cover sign continuity along axis 0 (``dot(q[t], q[t-1]) >= 0``)."""
    out = q_normalize(quats).copy()
    if out.shape[0] <= 1:
        return out
    for t in range(1, out.shape[0]):
        dots = np.sum(out[t] * out[t - 1], axis=-1, keepdims=True)
        flip = dots < 0.0
        if np.any(flip):
            out[t] = np.where(flip, -out[t], out[t])
    return out


def q_to_rotvec(q: np.ndarray) -> np.ndarray:
    """Unit quaternion ``(..., 4)`` (wxyz) -> rotation vector ``(..., 3)`` (angle * axis, radians)."""
    qn = q_normalize(q)
    # Canonical shortest arc: w >= 0
    neg = qn[..., :1] < 0.0
    qn = np.where(neg, -qn, qn)
    w = np.clip(qn[..., 0], -1.0, 1.0)
    v = qn[..., 1:]
    sin_half = np.linalg.norm(v, axis=-1)
    # Small-angle stable branch: 2 * atan2(sin_half, w) / sin_half -> 2 / w near 0
    small = sin_half < 1e-7
    safe_s = np.where(small, 1.0, sin_half)
    scale = np.where(small, 2.0, 2.0 * np.arctan2(safe_s, w) / safe_s)
    return v * scale[..., None]


def rotvec_to_q(rv: np.ndarray) -> np.ndarray:
    """Rotation vector ``(..., 3)`` (radians) -> unit quaternion ``(..., 4)`` (wxyz)."""
    v = np.asarray(rv, dtype=np.float64)
    theta = np.linalg.norm(v, axis=-1)
    half = 0.5 * theta
    small = theta < 1e-7
    safe_t = np.where(small, 1.0, theta)
    sinc = np.where(small, 0.5 - (theta * theta) / 48.0, np.sin(half) / safe_t)
    w = np.cos(half)
    xyz = v * sinc[..., None]
    return q_normalize(np.concatenate((w[..., None], xyz), axis=-1))


def q_slerp(q0: np.ndarray, q1: np.ndarray, alpha: float | np.ndarray) -> np.ndarray:
    """Shortest-arc SLERP between ``q0`` and ``q1`` (wxyz) at scalar or broadcastable ``alpha``."""
    a = q_normalize(q0)
    b = q_normalize(q1)
    dot = np.sum(a * b, axis=-1, keepdims=True)
    b = np.where(dot < 0.0, -b, b)
    dot = np.clip(np.abs(dot), 0.0, 1.0)
    t = np.asarray(alpha, dtype=np.float64)
    if t.ndim < a.ndim:
        t = t[..., None]
    linear = dot > 0.9995
    omega = np.arccos(np.where(linear, 0.0, dot))
    sin_o = np.where(linear, 1.0, np.sin(omega))
    s0 = np.where(linear, 1.0 - t, np.sin((1.0 - t) * omega) / sin_o)
    s1 = np.where(linear, t, np.sin(t * omega) / sin_o)
    return q_normalize(s0 * a + s1 * b)


def q_angular_velocity(quats: np.ndarray, dt: float) -> np.ndarray:
    """Per-step angular velocity ``ω[t] = rotvec(q[t-1]^-1 q[t]) / dt`` of shape ``(F, ..., 3)``."""
    qn = ensure_continuity(quats)
    n = qn.shape[0]
    out = np.zeros(qn.shape[:-1] + (3,), dtype=np.float64)
    if n <= 1 or dt <= 0.0:
        return out
    rel = q_mul(q_conj(qn[:-1]), qn[1:])
    out[1:] = q_to_rotvec(rel) / float(dt)
    return out


def q_from_matrix(rot: np.ndarray) -> np.ndarray:
    """Convert 3x3 rotation matrix ``(..., 3, 3)`` to unit quaternion ``(..., 4)`` (wxyz)."""
    m = np.asarray(rot, dtype=np.float64)
    orig_shape = m.shape[:-2]
    flat = m.reshape(-1, 3, 3)
    out = np.empty((len(flat), 4), dtype=np.float64)
    for i, r in enumerate(flat):
        tr = r[0, 0] + r[1, 1] + r[2, 2]
        if tr > 0.0:
            s = np.sqrt(tr + 1.0) * 2.0
            out[i] = (0.25 * s, (r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s)
        elif r[0, 0] > r[1, 1] and r[0, 0] > r[2, 2]:
            s = np.sqrt(max(1e-12, 1.0 + r[0, 0] - r[1, 1] - r[2, 2])) * 2.0
            out[i] = ((r[2, 1] - r[1, 2]) / s, 0.25 * s, (r[0, 1] + r[1, 0]) / s, (r[0, 2] + r[2, 0]) / s)
        elif r[1, 1] > r[2, 2]:
            s = np.sqrt(max(1e-12, 1.0 + r[1, 1] - r[0, 0] - r[2, 2])) * 2.0
            out[i] = ((r[0, 2] - r[2, 0]) / s, (r[0, 1] + r[1, 0]) / s, 0.25 * s, (r[1, 2] + r[2, 1]) / s)
        else:
            s = np.sqrt(max(1e-12, 1.0 + r[2, 2] - r[0, 0] - r[1, 1])) * 2.0
            out[i] = ((r[1, 0] - r[0, 1]) / s, (r[0, 2] + r[2, 0]) / s, (r[1, 2] + r[2, 1]) / s, 0.25 * s)
    return q_normalize(out.reshape(orig_shape + (4,)))


def q_to_matrix(q: np.ndarray) -> np.ndarray:
    """Convert unit quaternion ``(..., 4)`` (wxyz) to 3x3 rotation matrix ``(..., 3, 3)``."""
    qn = q_normalize(q)
    w, x, y, z = qn[..., 0], qn[..., 1], qn[..., 2], qn[..., 3]
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    r0 = np.stack((1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)), axis=-1)
    r1 = np.stack((2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)), axis=-1)
    r2 = np.stack((2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)), axis=-1)
    return np.stack((r0, r1, r2), axis=-2)


def q_from_two_vectors(v_from: np.ndarray, v_to: np.ndarray) -> np.ndarray:
    """Shortest-arc unit quaternion rotating 3-vector ``v_from`` onto ``v_to``."""
    a = np.asarray(v_from, dtype=np.float64)
    b = np.asarray(v_to, dtype=np.float64)
    na = np.linalg.norm(a)
    nb = np.linalg.norm(b)
    if na < 1e-12 or nb < 1e-12:
        return np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64)
    a = a / na
    b = b / nb
    dot = float(np.dot(a, b))
    if dot > 0.999999:
        return np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64)
    if dot < -0.999999:
        axis = np.cross(np.array((1.0, 0.0, 0.0)), a)
        if np.linalg.norm(axis) < 1e-5:
            axis = np.cross(np.array((0.0, 1.0, 0.0)), a)
        axis = axis / np.linalg.norm(axis)
        return np.array((0.0, axis[0], axis[1], axis[2]), dtype=np.float64)
    c = np.cross(a, b)
    return q_normalize(np.array((1.0 + dot, c[0], c[1], c[2]), dtype=np.float64))
