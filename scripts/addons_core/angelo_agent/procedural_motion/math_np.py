# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy math replacements for SciPy spatial/interpolation/signal/special routines plus LH->RH conversion.

All rotations use scalar-last XYZW quaternions (matching SciPy / Ajian Motion) and float64 geometry math.
Zero SciPy dependency — runs natively inside Blender's bundled Python across macOS, Windows, and Linux.
"""

import math

import numpy as np

_INV_SQRT2 = 1.0 / math.sqrt(2.0)


# ---------------------------------------------------------------------------
# Left-handed (+X right, +Y up, +Z forward) <-> Right-handed (+X left, +Y up, +Z forward)
# Similarity reflection S = diag(-1, 1, 1): det(S R S) = +1, axial pseudovector q_rh = q_lh * [1, -1, -1, 1].
# ---------------------------------------------------------------------------

_S_DIAG = np.array([-1.0, 1.0, 1.0], dtype=np.float64)
_S_MAT = np.diag(_S_DIAG)
_Q_SIGN = np.array([1.0, -1.0, -1.0, 1.0], dtype=np.float64)


def lh_to_rh_positions(p):
    """Reflect positions via S = diag(-1, 1, 1) (leftUpperArm -X -> +X)."""
    return np.asarray(p, dtype=np.float64) * _S_DIAG


def lh_to_rh_matrices(R):
    """Apply similarity transform R_rh = S @ R_lh @ S (preserves det=+1 and bone rigidity)."""
    arr = np.asarray(R, dtype=np.float64)
    return np.einsum("ij,...jk,kl->...il", _S_MAT, arr, _S_MAT)


def lh_to_rh_quats_xyzw(q):
    """Convert scalar-last XYZW quaternions under S = diag(-1, 1, 1): [qx, -qy, -qz, qw]."""
    return np.asarray(q, dtype=np.float64) * _Q_SIGN


# ---------------------------------------------------------------------------
# Pure-NumPy Rotation (scalar-last XYZW, matching scipy.spatial.transform.Rotation)
# ---------------------------------------------------------------------------

def _normalize_quats(q):
    q = np.asarray(q, dtype=np.float64)
    n = np.linalg.norm(q, axis=-1, keepdims=True)
    out = np.where(n > 1e-12, q / np.maximum(n, 1e-12), np.array([0.0, 0.0, 0.0, 1.0]))
    return out


def _quat_to_matrix(q):
    q = _normalize_quats(q)
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    m = np.empty(q.shape[:-1] + (3, 3), dtype=np.float64)
    m[..., 0, 0] = 1.0 - 2.0 * (yy + zz)
    m[..., 0, 1] = 2.0 * (xy - wz)
    m[..., 0, 2] = 2.0 * (xz + wy)
    m[..., 1, 0] = 2.0 * (xy + wz)
    m[..., 1, 1] = 1.0 - 2.0 * (xx + zz)
    m[..., 1, 2] = 2.0 * (yz - wx)
    m[..., 2, 0] = 2.0 * (xz - wy)
    m[..., 2, 1] = 2.0 * (yz + wx)
    m[..., 2, 2] = 1.0 - 2.0 * (xx + yy)
    return m


def _matrix_to_quat(M):
    """Shepperd largest-diagonal branch matrix -> XYZW quaternion (stable near pi)."""
    M = np.asarray(M, dtype=np.float64)
    shape = M.shape[:-2]
    m = M.reshape(-1, 3, 3)
    n = m.shape[0]
    q = np.empty((n, 4), dtype=np.float64)

    t0 = m[:, 0, 0] + m[:, 1, 1] + m[:, 2, 2]
    c0 = t0 > 0.0
    c1 = (~c0) & (m[:, 0, 0] >= m[:, 1, 1]) & (m[:, 0, 0] >= m[:, 2, 2])
    c2 = (~c0) & (~c1) & (m[:, 1, 1] >= m[:, 2, 2])
    c3 = (~c0) & (~c1) & (~c2)

    if np.any(c0):
        s = np.sqrt(np.maximum(1.0 + t0[c0], 1e-16)) * 2.0
        q[c0, 3] = 0.25 * s
        q[c0, 0] = (m[c0, 2, 1] - m[c0, 1, 2]) / s
        q[c0, 1] = (m[c0, 0, 2] - m[c0, 2, 0]) / s
        q[c0, 2] = (m[c0, 1, 0] - m[c0, 0, 1]) / s
    if np.any(c1):
        s = np.sqrt(np.maximum(1.0 + m[c1, 0, 0] - m[c1, 1, 1] - m[c1, 2, 2], 1e-16)) * 2.0
        q[c1, 3] = (m[c1, 2, 1] - m[c1, 1, 2]) / s
        q[c1, 0] = 0.25 * s
        q[c1, 1] = (m[c1, 0, 1] + m[c1, 1, 0]) / s
        q[c1, 2] = (m[c1, 0, 2] + m[c1, 2, 0]) / s
    if np.any(c2):
        s = np.sqrt(np.maximum(1.0 + m[c2, 1, 1] - m[c2, 0, 0] - m[c2, 2, 2], 1e-16)) * 2.0
        q[c2, 3] = (m[c2, 0, 2] - m[c2, 2, 0]) / s
        q[c2, 0] = (m[c2, 0, 1] + m[c2, 1, 0]) / s
        q[c2, 1] = 0.25 * s
        q[c2, 2] = (m[c2, 1, 2] + m[c2, 2, 1]) / s
    if np.any(c3):
        s = np.sqrt(np.maximum(1.0 + m[c3, 2, 2] - m[c3, 0, 0] - m[c3, 1, 1], 1e-16)) * 2.0
        q[c3, 3] = (m[c3, 1, 0] - m[c3, 0, 1]) / s
        q[c3, 0] = (m[c3, 0, 2] + m[c3, 2, 0]) / s
        q[c3, 1] = (m[c3, 1, 2] + m[c3, 2, 1]) / s
        q[c3, 2] = 0.25 * s

    q = _normalize_quats(q)
    return q.reshape(shape + (4,))


def _rotvec_to_quat(rv):
    rv = np.asarray(rv, dtype=np.float64)
    angles = np.linalg.norm(rv, axis=-1, keepdims=True)
    half = 0.5 * angles
    small = angles < 1e-6
    scale = np.where(small, 0.5 - (angles * angles) / 48.0, np.sin(half) / np.where(small, 1.0, angles))
    w = np.where(small, 1.0 - (angles * angles) / 8.0, np.cos(half))
    return _normalize_quats(np.concatenate([rv * scale, w], axis=-1))


def _quat_to_rotvec(q):
    q = _normalize_quats(q).copy()
    flip = q[..., 3] < 0.0
    q[flip] *= -1.0
    v = q[..., :3]
    w = np.clip(q[..., 3], -1.0, 1.0)
    sin_h = np.linalg.norm(v, axis=-1)
    half = np.arctan2(sin_h, w)
    small = sin_h < 1e-7
    scale = np.where(small, 2.0 / np.maximum(w, 1e-12), 2.0 * half / np.where(small, 1.0, sin_h))
    return v * scale[..., None]


def _axis_rot_matrix(axis_idx, ang):
    c = np.cos(ang)
    s = np.sin(ang)
    m = np.zeros(ang.shape + (3, 3), dtype=np.float64)
    if axis_idx == 0:
        m[..., 0, 0] = 1.0
        m[..., 1, 1], m[..., 1, 2] = c, -s
        m[..., 2, 1], m[..., 2, 2] = s, c
    elif axis_idx == 1:
        m[..., 1, 1] = 1.0
        m[..., 0, 0], m[..., 0, 2] = c, s
        m[..., 2, 0], m[..., 2, 2] = -s, c
    else:
        m[..., 2, 2] = 1.0
        m[..., 0, 0], m[..., 0, 1] = c, -s
        m[..., 1, 0], m[..., 1, 1] = s, c
    return m


class Rotation:
    """Minimal pure-NumPy stand-in for ``scipy.spatial.transform.Rotation``."""

    def __init__(self, quat, single=False):
        self._q = _normalize_quats(quat)
        self._single = bool(single)

    @classmethod
    def from_quat(cls, q):
        arr = np.asarray(q, dtype=np.float64)
        single = arr.ndim == 1
        return cls(arr, single=single)

    @classmethod
    def from_matrix(cls, M):
        arr = np.asarray(M, dtype=np.float64)
        single = arr.ndim == 2
        return cls(_matrix_to_quat(arr), single=single)

    @classmethod
    def from_rotvec(cls, rv):
        arr = np.asarray(rv, dtype=np.float64)
        single = arr.ndim == 1
        return cls(_rotvec_to_quat(arr), single=single)

    @classmethod
    def from_euler(cls, seq, angles, degrees=False):
        arr = np.asarray(angles, dtype=np.float64)
        if degrees:
            arr = np.deg2rad(arr)
        single = arr.ndim == 1
        if single:
            arr = arr[None, :]
        intrinsic = seq.isupper()
        axes = [{"x": 0, "y": 1, "z": 2}[ch.lower()] for ch in seq]
        if len(axes) != arr.shape[-1]:
            raise ValueError(f"Euler sequence {seq!r} length mismatch with {arr.shape}")
        mats = [_axis_rot_matrix(ax, arr[..., i]) for i, ax in enumerate(axes)]
        if intrinsic:
            M = mats[0]
            for nxt in mats[1:]:
                M = M @ nxt
        else:
            M = mats[-1]
            for nxt in reversed(mats[:-1]):
                M = M @ nxt
        out = cls.from_matrix(M[0] if single else M)
        out._single = single
        return out

    def as_quat(self):
        return self._q.copy()

    def as_matrix(self):
        return _quat_to_matrix(self._q)

    def as_rotvec(self):
        return _quat_to_rotvec(self._q)

    def mean(self, weights=None):
        """Markley L2 chordal rotation mean via top eigenvector of sum(w_i q_i q_i^T)."""
        q = self._q.reshape(-1, 4)
        if weights is None:
            w = np.ones(len(q), dtype=np.float64)
        else:
            w = np.asarray(weights, dtype=np.float64).reshape(-1)
        A = (q * w[:, None]).T @ q
        eigvals, eigvecs = np.linalg.eigh(A)
        best = eigvecs[:, int(np.argmax(eigvals))]
        if best[3] < 0.0:
            best = -best
        return Rotation(best, single=True)


# ---------------------------------------------------------------------------
# Special functions: ndtr, expit
# ---------------------------------------------------------------------------

def ndtr(x):
    """Standard normal CDF: 0.5 * erfc(-x / sqrt(2)) (avoids negative-tail cancellation)."""
    arr = np.asarray(x, dtype=np.float64)
    if arr.ndim == 0:
        return float(0.5 * math.erfc(-float(arr) * _INV_SQRT2))
    flat = np.fromiter(
        (0.5 * math.erfc(-v * _INV_SQRT2) for v in arr.ravel()),
        dtype=np.float64,
        count=arr.size,
    )
    return flat.reshape(arr.shape)


def expit(x):
    """Overflow-proof logistic sigmoid: exp(-logaddexp(0, -x))."""
    arr = np.asarray(x, dtype=np.float64)
    return np.exp(-np.logaddexp(0.0, -arr))


# ---------------------------------------------------------------------------
# 1D Gaussian filter (edge replication or periodic wrap, float64)
# ---------------------------------------------------------------------------

def gaussian_filter1d(x, sigma, axis=0, mode="nearest", truncate=4.0):
    """Pure-NumPy equivalent of ``scipy.ndimage.gaussian_filter1d``."""
    arr = np.asarray(x, dtype=np.float64)
    sig = float(sigma)
    if sig <= 0.0 or arr.shape[axis] <= 1:
        return arr.copy()
    radius = int(truncate * sig + 0.5)
    if radius <= 0:
        return arr.copy()
    k = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (k / sig) ** 2)
    kernel /= kernel.sum()

    moved = np.moveaxis(arr, axis, 0)
    n = moved.shape[0]
    rest = moved.shape[1:]
    flat = moved.reshape(n, -1)
    pad_mode = "wrap" if mode == "wrap" else "edge"
    padded = np.pad(flat, ((radius, radius), (0, 0)), mode=pad_mode)
    # Vectorized convolution along axis 0
    out = np.zeros_like(flat)
    for idx, w in enumerate(kernel):
        out += w * padded[idx : idx + n]
    return np.moveaxis(out.reshape((n,) + rest), 0, axis)


# ---------------------------------------------------------------------------
# Fritsch-Butland PCHIP (exact SciPy PchipInterpolator parity)
# ---------------------------------------------------------------------------

def _pchip_edge_slope(h0, h1, m0, m1):
    d = ((2.0 * h0 + h1) * m0 - h0 * m1) / (h0 + h1)
    # Zero out if sign differs from m0; clamp to 3*m0 if sign(m0) != sign(m1)
    same_m0 = np.sign(d) == np.sign(m0)
    d = np.where(same_m0, d, 0.0)
    diff_m = np.sign(m0) != np.sign(m1)
    cap = 3.0 * m0
    d = np.where(diff_m & (np.abs(d) > np.abs(cap)), cap, d)
    return d


def pchip_interp(xk, yk, x_eval):
    """Fritsch-Butland monotone cubic Hermite interpolator matching ``scipy.interpolate.PchipInterpolator``."""
    xk = np.asarray(xk, dtype=np.float64)
    yk = np.asarray(yk, dtype=np.float64)
    scalar_y = yk.ndim == 1
    if scalar_y:
        yk = yk[:, None]
    n = len(xk)
    if n < 2:
        raise ValueError("pchip_interp requires at least 2 knots")
    xe = np.asarray(x_eval, dtype=np.float64)
    scalar_x = xe.ndim == 0
    xe_1d = np.atleast_1d(xe)

    hk = np.diff(xk)[:, None]
    mk = np.diff(yk, axis=0) / hk
    if n == 2:
        dk = np.vstack([mk[0], mk[0]])
    else:
        dk = np.zeros_like(yk)
        m0 = mk[:-1]
        m1 = mk[1:]
        same = (m0 * m1) > 0.0
        w1 = 2.0 * hk[1:] + hk[:-1]
        w2 = hk[1:] + 2.0 * hk[:-1]
        # Safe harmonic mean
        safe_m0 = np.where(same, m0, 1.0)
        safe_m1 = np.where(same, m1, 1.0)
        dk[1:-1] = np.where(same, (w1 + w2) / (w1 / safe_m0 + w2 / safe_m1), 0.0)
        dk[0] = _pchip_edge_slope(hk[0], hk[1], mk[0], mk[1])
        dk[-1] = _pchip_edge_slope(hk[-1], hk[-2], mk[-1], mk[-2])

    idx = np.clip(np.searchsorted(xk, xe_1d, side="right") - 1, 0, n - 2)
    h = (xk[idx + 1] - xk[idx])[:, None]
    t = ((xe_1d - xk[idx])[:, None]) / h
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    out = h00 * yk[idx] + h10 * h * dk[idx] + h01 * yk[idx + 1] + h11 * h * dk[idx + 1]
    if scalar_y:
        out = out[:, 0]
    if scalar_x:
        return float(out[0]) if scalar_y else out[0]
    return out


# ---------------------------------------------------------------------------
# CubicSpline (supports 'clamped', 'not-a-knot', and explicit ((1, d0), (1, d1)))
# ---------------------------------------------------------------------------

def _solve_tridiagonal(a, b, c, d):
    """Thomas algorithm for tridiagonal system; ``d`` has shape [N, D]."""
    n = len(b)
    cp = np.empty(n, dtype=np.float64)
    dp = np.empty_like(d, dtype=np.float64)
    cp[0] = c[0] / b[0]
    dp[0] = d[0] / b[0]
    for i in range(1, n):
        denom = b[i] - a[i] * cp[i - 1]
        cp[i] = c[i] / denom if i < n - 1 else 0.0
        dp[i] = (d[i] - a[i] * dp[i - 1]) / denom
    x = np.empty_like(d, dtype=np.float64)
    x[-1] = dp[-1]
    for i in range(n - 2, -1, -1):
        x[i] = dp[i] - cp[i] * x[i + 1]
    return x


def cubic_spline(xk, yk, x_eval, bc_type="not-a-knot"):
    """Pure-NumPy cubic spline supporting ``'clamped'``, ``'not-a-knot'``, and ``((1, d0), (1, d1))``."""
    xk = np.asarray(xk, dtype=np.float64)
    yk = np.asarray(yk, dtype=np.float64)
    scalar_y = yk.ndim == 1
    if scalar_y:
        yk = yk[:, None]
    n, dim = yk.shape
    if n < 2:
        raise ValueError("cubic_spline requires at least 2 knots")
    xe = np.asarray(x_eval, dtype=np.float64)
    scalar_x = xe.ndim == 0
    xe_1d = np.atleast_1d(xe)

    h = np.diff(xk)
    dx = np.diff(yk, axis=0) / h[:, None]

    if bc_type == "clamped":
        d0 = np.zeros(dim, dtype=np.float64)
        d1 = np.zeros(dim, dtype=np.float64)
        bc_mode = "first"
    elif isinstance(bc_type, (tuple, list)) and len(bc_type) == 2 and bc_type[0][0] == 1 and bc_type[1][0] == 1:
        d0 = np.broadcast_to(np.asarray(bc_type[0][1], dtype=np.float64), (dim,)).copy()
        d1 = np.broadcast_to(np.asarray(bc_type[1][1], dtype=np.float64), (dim,)).copy()
        bc_mode = "first"
    else:
        bc_mode = "not-a-knot"

    if n == 2:
        if bc_mode == "first":
            s = np.vstack([d0, d1])
        else:
            s = np.vstack([dx[0], dx[0]])
    elif bc_mode == "first":
        # Solve for interior slopes s[1..n-2] via tridiagonal system
        m = n - 2
        a = np.zeros(m, dtype=np.float64)
        b = np.zeros(m, dtype=np.float64)
        c = np.zeros(m, dtype=np.float64)
        rhs = np.zeros((m, dim), dtype=np.float64)
        for i in range(1, n - 1):
            hi_1, hi = h[i - 1], h[i]
            row = i - 1
            a[row] = hi
            b[row] = 2.0 * (hi_1 + hi)
            c[row] = hi_1
            rhs[row] = 3.0 * (hi * dx[i - 1] + hi_1 * dx[i])
        rhs[0] -= a[0] * d0
        rhs[-1] -= c[-1] * d1
        a[0] = 0.0
        c[-1] = 0.0
        s_mid = _solve_tridiagonal(a, b, c, rhs)
        s = np.vstack([d0[None, :], s_mid, d1[None, :]])
    else:
        # Not-a-knot (exact for n >= 3; dense solve is tiny since n <= 32 in gait/sprint)
        A = np.zeros((n, n), dtype=np.float64)
        rhs = np.zeros((n, dim), dtype=np.float64)
        for i in range(1, n - 1):
            A[i, i - 1] = h[i]
            A[i, i] = 2.0 * (h[i - 1] + h[i])
            A[i, i + 1] = h[i - 1]
            rhs[i] = 3.0 * (h[i] * dx[i - 1] + h[i - 1] * dx[i])
        if n == 3:
            # Quadratic fit through 3 points
            A[0, 0], A[0, 1] = 1.0, 1.0
            rhs[0] = 2.0 * dx[0]
            A[-1, -2], A[-1, -1] = 1.0, 1.0
            rhs[-1] = 2.0 * dx[-1]
        else:
            d_0 = h[0] + h[1]
            A[0, 0] = h[1]
            A[0, 1] = d_0
            rhs[0] = ((h[0] + 2.0 * d_0) * h[1] * dx[0] + h[0] * h[0] * dx[1]) / d_0
            d_n = h[-2] + h[-1]
            A[-1, -2] = d_n
            A[-1, -1] = h[-2]
            rhs[-1] = (h[-1] * h[-1] * dx[-2] + (2.0 * d_n + h[-1]) * h[-2] * dx[-1]) / d_n
        s = np.linalg.solve(A, rhs)

    idx = np.clip(np.searchsorted(xk, xe_1d, side="right") - 1, 0, n - 2)
    hi = h[idx][:, None]
    t = ((xe_1d - xk[idx])[:, None]) / hi
    t2 = t * t
    t3 = t2 * t
    out = (
        (2.0 * t3 - 3.0 * t2 + 1.0) * yk[idx]
        + (t3 - 2.0 * t2 + t) * hi * s[idx]
        + (-2.0 * t3 + 3.0 * t2) * yk[idx + 1]
        + (t3 - t2) * hi * s[idx + 1]
    )
    if scalar_y:
        out = out[:, 0]
    if scalar_x:
        return float(out[0]) if scalar_y else out[0]
    return out


# ---------------------------------------------------------------------------
# Clamped cubic B-spline basis (de Boor, matching BSpline(..., eye(n), 3))
# ---------------------------------------------------------------------------

def bspline_basis_cubic(x, n):
    """Evaluate all ``n`` clamped cubic B-spline basis functions on ``x in [0, 1]`` -> ``[len(x), n]``."""
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    k = 3
    knots = np.concatenate([np.zeros(k), np.linspace(0.0, 1.0, n - k + 1), np.ones(k)])
    m = len(x)
    B = np.zeros((m, n), dtype=np.float64)
    # Right-endpoint clamped span in [k, n - 1]
    spans = np.clip(np.searchsorted(knots, x, side="right") - 1, k, n - 1)
    for row in range(m):
        u = float(x[row])
        span = int(spans[row])
        N = np.zeros(k + 1, dtype=np.float64)
        N[0] = 1.0
        left = np.zeros(k + 1, dtype=np.float64)
        right = np.zeros(k + 1, dtype=np.float64)
        for j in range(1, k + 1):
            left[j] = u - knots[span + 1 - j]
            right[j] = knots[span + j] - u
            saved = 0.0
            for r in range(j):
                denom = right[r + 1] + left[j - r]
                temp = N[r] / denom if denom > 1e-15 else 0.0
                N[r] = saved + right[r + 1] * temp
                saved = left[j - r] * temp
            N[j] = saved
        B[row, span - k : span + 1] = N
    return B
