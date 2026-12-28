# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared robust estimation primitives (Huber, Tukey biweight, GNC annealing, IRLS) (NO_NUMPY_OK).

Used by VFX Matchmove (camera/planar bundle adjustment & sliding-track quarantine),
LiDAR plane fitting, and 3DGS outlier estimation. Zero SciPy dependency.
"""

from __future__ import annotations

import math


def huber_weight(residual: float, sigma: float) -> float:
    """Huber M-estimator weight for a scalar residual with scale ``sigma``."""
    s = max(float(sigma), 1e-12)
    a = abs(float(residual))
    return 1.0 if a <= s else (s / a)


def tukey_weight(residual: float, c: float) -> float:
    """Tukey biweight (hard redescending) M-estimator weight; returns 0 when |r| >= c."""
    cut = max(float(c), 1e-12)
    u = abs(float(residual)) / cut
    if u >= 1.0:
        return 0.0
    t = 1.0 - u * u
    return t * t


def gnc_weight(residual: float, sigma: float, mu: float) -> float:
    """Graduated Non-Convexity (GNC-TLS) weight annealing from convex (mu->0+) to hard TLS (mu->inf)."""
    s2 = max(float(sigma), 1e-12) ** 2
    r2 = float(residual) ** 2
    m = max(float(mu), 1e-6)
    lo = s2 * m / (m + 1.0)
    hi = s2 * (m + 1.0) / m
    if r2 <= lo:
        return 1.0
    if r2 >= hi:
        return 0.0
    num = math.sqrt(s2 * m * (m + 1.0) / max(r2, 1e-18)) - m
    return max(0.0, min(1.0, num))


def mad_sigma(residuals, floor: float = 1e-6) -> float:
    """Robust scale estimate via 1.4826 * median(|r - median(r)|) with lower floor."""
    vals = [float(x) for x in residuals if math.isfinite(float(x))]
    if not vals:
        return float(floor)
    vals.sort()
    n = len(vals)
    med = vals[n // 2] if (n % 2 == 1) else 0.5 * (vals[n // 2 - 1] + vals[n // 2])
    devs = sorted(abs(v - med) for v in vals)
    mad = devs[n // 2] if (n % 2 == 1) else 0.5 * (devs[n // 2 - 1] + devs[n // 2])
    return max(1.4826 * mad, float(floor))


def irls_weights(residuals, *, sigma: float = 1.5, mode: str = "HUBER", mu: float = 1.0):
    """Compute per-sample IRLS weights for ``HUBER``, ``TUKEY``, or ``GNC``."""
    m = str(mode or "HUBER").upper()
    if m == "TUKEY":
        return [tukey_weight(r, sigma) for r in residuals]
    if m == "GNC":
        return [gnc_weight(r, sigma, mu) for r in residuals]
    return [huber_weight(r, sigma) for r in residuals]


def weighted_least_squares_np(A, b, weights=None, *, ridge: float = 1e-9):
    """Solve damped weighted least squares ``min ||W^{1/2}(Ax - b)||^2 + ridge||x||^2`` with NumPy."""
    import numpy as np

    Am = np.asarray(A, dtype=np.float64)
    bv = np.asarray(b, dtype=np.float64).reshape(-1)
    n_rows, n_cols = Am.shape
    if weights is None:
        w = np.ones(n_rows, dtype=np.float64)
    else:
        w = np.maximum(np.asarray(weights, dtype=np.float64).reshape(-1), 0.0)
    Aw = Am * w[:, None]
    H = Aw.T @ Am + float(ridge) * np.eye(n_cols, dtype=np.float64)
    g = Aw.T @ bv
    try:
        return np.linalg.solve(H, g)
    except np.linalg.LinAlgError:
        return np.linalg.lstsq(H, g, rcond=None)[0]


def gnc_irls_linear_np(A, b, *, sigma: float = 1.5, huber_iters: int = 4, tukey_iters: int = 4, ridge: float = 1e-9):
    """Two-stage robust linear solver: Huber warm-start -> annealed GNC -> Tukey polish."""
    import numpy as np

    Am = np.asarray(A, dtype=np.float64)
    bv = np.asarray(b, dtype=np.float64).reshape(-1)
    n = Am.shape[0]
    if n == 0:
        return np.zeros(Am.shape[1], dtype=np.float64), np.zeros(0, dtype=np.float64)
    w = np.ones(n, dtype=np.float64)
    x = weighted_least_squares_np(Am, bv, w, ridge=ridge)
    s0 = max(float(sigma), 1e-6)
    # Stage 1: GNC-TLS annealing from convex (mu=0.25) toward hard TLS (mu=16)
    for k in range(max(1, int(huber_iters))):
        res = Am @ x - bv
        mu = 0.25 * (4.0 ** k)
        w = np.array([gnc_weight(r, s0 * 2.5, mu) for r in res], dtype=np.float64)
        if float(w.sum()) < max(1.0, float(Am.shape[1])):
            w = np.array([huber_weight(r, s0 * 2.0) for r in res], dtype=np.float64)
        x = weighted_least_squares_np(Am, bv, w, ridge=ridge)
    # Stage 2: Tukey redescending polish once inlier set is stable
    cut = 4.685 * s0
    for _ in range(max(0, int(tukey_iters))):
        res = Am @ x - bv
        w_new = np.array([tukey_weight(r, cut) for r in res], dtype=np.float64)
        if float(w_new.sum()) < max(1.0, float(Am.shape[1])):
            break
        w = w_new
        x = weighted_least_squares_np(Am, bv, w, ridge=ridge)
    return x, w


def gric_score(residuals, *, sigma: float, d: int, r: int, k: int) -> float:
    """Torr's Geometric Robust Information Criterion (GRIC) for model selection (H vs F/E)."""
    vals = [float(x) for x in residuals]
    n = len(vals)
    if n == 0:
        return 0.0
    s2 = max(float(sigma), 1e-6) ** 2
    lam1 = math.log(max(float(r), 2.0))
    lam2 = math.log(max(float(r * n), 2.0))
    lam3 = 2.0 * max(1, int(r - d))
    err_sum = sum(min((v * v) / s2, lam3) for v in vals)
    return err_sum + lam1 * float(d) * float(n) + lam2 * float(k)


__all__ = (
    "gnc_irls_linear_np",
    "gnc_weight",
    "gric_score",
    "huber_weight",
    "irls_weights",
    "mad_sigma",
    "tukey_weight",
    "weighted_least_squares_np",
)
