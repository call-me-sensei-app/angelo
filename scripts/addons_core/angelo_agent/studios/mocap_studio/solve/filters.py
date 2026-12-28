# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Velocity-aware quaternion One-Euro filter, tangent-space Savitzky-Golay & Euler unwrapping.

All quaternion filters enforce double-cover hemisphere continuity BEFORE filtering and AGAIN on
output so Blender F-curves never receive 360-degree sign-flip spikes.
"""

from __future__ import annotations

import math

import numpy as np

from .quat import ensure_continuity, q_conj, q_mul, q_normalize, q_slerp, q_to_rotvec, rotvec_to_q


def _smoothing_alpha(cutoff_hz: float | np.ndarray, dt: float) -> float | np.ndarray:
    fc = np.maximum(1e-4, cutoff_hz)
    tau = 1.0 / (2.0 * math.pi * fc)
    return 1.0 / (1.0 + tau / max(1e-6, float(dt)))


def one_euro_positions(
    positions: np.ndarray,
    *,
    fps: float = 30.0,
    min_cutoff_hz: float = 1.5,
    beta: float = 0.35,
    d_cutoff_hz: float = 1.0,
) -> np.ndarray:
    """Adaptive One-Euro filter on position trajectories ``(F, ..., 3)``."""
    x = np.asarray(positions, dtype=np.float64)
    if x.shape[0] <= 1:
        return x.copy()
    dt = 1.0 / max(1.0, float(fps))
    a_d = float(_smoothing_alpha(d_cutoff_hz, dt))
    out = np.empty_like(x)
    out[0] = x[0]
    dx_hat = np.zeros_like(x[0])
    for t in range(1, x.shape[0]):
        dx = (x[t] - out[t - 1]) / dt
        dx_hat = a_d * dx + (1.0 - a_d) * dx_hat
        speed = np.linalg.norm(dx_hat, axis=-1, keepdims=True)
        fc = float(min_cutoff_hz) + float(beta) * speed
        alpha = _smoothing_alpha(fc, dt)
        out[t] = alpha * x[t] + (1.0 - alpha) * out[t - 1]
    return out


def one_euro_quaternions(
    quats: np.ndarray,
    *,
    fps: float = 30.0,
    min_cutoff_hz: float = 1.5,
    beta: float = 0.35,
    d_cutoff_hz: float = 1.0,
) -> np.ndarray:
    """Velocity-aware One-Euro filter on unit quaternions ``(F, ..., 4)`` (wxyz).

    Computes angular velocity in the Lie algebra ``ω = rotvec(q[t-1]^-1 q[t]) / dt``, adapts
    cutoff ``fc = min_cutoff_hz + beta * |ω_hat|`` so fast kicks/punches stay crisp while idle
    tremor is damped, and updates via shortest-arc SLERP.
    """
    q = ensure_continuity(quats)
    if q.shape[0] <= 1:
        return q
    dt = 1.0 / max(1.0, float(fps))
    a_d = float(_smoothing_alpha(d_cutoff_hz, dt))
    out = np.empty_like(q)
    out[0] = q[0]
    omega_hat = np.zeros(q.shape[1:-1] + (3,), dtype=np.float64)
    for t in range(1, q.shape[0]):
        omega = q_to_rotvec(q_mul(q_conj(out[t - 1]), q[t])) / dt
        omega_hat = a_d * omega + (1.0 - a_d) * omega_hat
        speed = np.linalg.norm(omega_hat, axis=-1)
        fc = float(min_cutoff_hz) + float(beta) * speed
        alpha = _smoothing_alpha(fc, dt)
        out[t] = q_slerp(out[t - 1], q[t], alpha)
    return ensure_continuity(out)


def _savgol_center_weights(window: int, polyorder: int) -> np.ndarray:
    half = window // 2
    t = np.arange(-half, half + 1, dtype=np.float64)
    vander = np.vstack([t ** k for k in range(polyorder + 1)]).T
    pinv = np.linalg.pinv(vander)
    return pinv[0]  # Evaluates fitted polynomial at t = 0 (window center)


def savgol_quaternions(quats: np.ndarray, *, window: int = 7, polyorder: int = 3) -> np.ndarray:
    """Tangent-space Savitzky-Golay filter evaluated in the local Lie algebra at each window center."""
    q = ensure_continuity(quats)
    n = q.shape[0]
    w = int(window)
    if w % 2 == 0:
        w += 1
    w = max(3, min(w, n if n % 2 == 1 else n - 1))
    p = max(1, min(int(polyorder), w - 1))
    if n < 3 or w < 3:
        return q
    weights = _savgol_center_weights(w, p)
    half = w // 2
    out = q.copy()
    for t in range(n):
        lo = max(0, t - half)
        hi = min(n, t + half + 1)
        idx = np.clip(np.arange(t - half, t + half + 1), 0, n - 1)
        center = q[t]
        rel = q_mul(np.broadcast_to(q_conj(center), q[idx].shape), q[idx])
        tangents = q_to_rotvec(rel)  # (w, ..., 3)
        # Weighted combination across window axis 0
        w_b = weights.reshape((w,) + (1,) * (tangents.ndim - 1))
        smoothed_tv = np.sum(tangents * w_b, axis=0)
        out[t] = q_mul(center, rotvec_to_q(smoothed_tv))
    return ensure_continuity(out)


def savgol_positions(positions: np.ndarray, *, window: int = 7, polyorder: int = 3) -> np.ndarray:
    """Savitzky-Golay polynomial smoothing for position trajectories ``(F, ..., 3)``."""
    x = np.asarray(positions, dtype=np.float64)
    n = x.shape[0]
    w = int(window)
    if w % 2 == 0:
        w += 1
    w = max(3, min(w, n if n % 2 == 1 else n - 1))
    p = max(1, min(int(polyorder), w - 1))
    if n < 3 or w < 3:
        return x.copy()
    weights = _savgol_center_weights(w, p)
    half = w // 2
    out = np.empty_like(x)
    for t in range(n):
        idx = np.clip(np.arange(t - half, t + half + 1), 0, n - 1)
        w_b = weights.reshape((w,) + (1,) * (x.ndim - 1))
        out[t] = np.sum(x[idx] * w_b, axis=0)
    return out


def unwrap_euler_curves(eulers_rad: np.ndarray) -> np.ndarray:
    """Unwrap Euler angle curves ``(F, ..., 3)`` in radians to remove ±2π gimbal wrap discontinuities."""
    arr = np.asarray(eulers_rad, dtype=np.float64)
    if arr.shape[0] <= 1:
        return arr.copy()
    return np.unwrap(arr, axis=0)


class LiveOneEuroFilter:
    """Stateful real-time single-frame One-Euro filter for VCam and live bone/tracker smoothing."""

    def __init__(self, *, min_cutoff_hz: float = 2.0, beta: float = 0.4, d_cutoff_hz: float = 1.0):
        self.min_cutoff_hz = float(min_cutoff_hz)
        self.beta = float(beta)
        self.d_cutoff_hz = float(d_cutoff_hz)
        self._pos_hat: np.ndarray | None = None
        self._vel_hat: np.ndarray | None = None
        self._q_hat: np.ndarray | None = None
        self._omega_hat: np.ndarray | None = None
        self._last_t: float | None = None

    def reset(self) -> None:
        self._pos_hat = self._vel_hat = self._q_hat = self._omega_hat = None
        self._last_t = None

    def update(self, pos: np.ndarray | None, quat_wxyz: np.ndarray | None, t_sec: float):
        """Filter one incoming ``(pos, quat_wxyz)`` sample at timestamp ``t_sec``."""
        dt = 1.0 / 60.0 if self._last_t is None else max(1e-4, min(0.25, float(t_sec) - self._last_t))
        self._last_t = float(t_sec)
        a_d = float(_smoothing_alpha(self.d_cutoff_hz, dt))

        p_out = None
        if pos is not None:
            p = np.asarray(pos, dtype=np.float64)
            if self._pos_hat is None:
                self._pos_hat = p.copy()
                self._vel_hat = np.zeros_like(p)
            else:
                v = (p - self._pos_hat) / dt
                self._vel_hat = a_d * v + (1.0 - a_d) * self._vel_hat
                fc = self.min_cutoff_hz + self.beta * float(np.linalg.norm(self._vel_hat))
                a = float(_smoothing_alpha(fc, dt))
                self._pos_hat = a * p + (1.0 - a) * self._pos_hat
            p_out = self._pos_hat.copy()

        q_out = None
        if quat_wxyz is not None:
            q = q_normalize(np.asarray(quat_wxyz, dtype=np.float64))
            if self._q_hat is None:
                self._q_hat = q.copy()
                self._omega_hat = np.zeros(3, dtype=np.float64)
            else:
                if float(np.dot(self._q_hat, q)) < 0.0:
                    q = -q
                omega = q_to_rotvec(q_mul(q_conj(self._q_hat), q)) / dt
                self._omega_hat = a_d * omega + (1.0 - a_d) * self._omega_hat
                fc = self.min_cutoff_hz + self.beta * float(np.linalg.norm(self._omega_hat))
                a = float(_smoothing_alpha(fc, dt))
                self._q_hat = q_slerp(self._q_hat, q, a)
            q_out = self._q_hat.copy()

        return p_out, q_out
