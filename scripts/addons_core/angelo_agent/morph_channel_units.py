# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lossless dyadic unit scaling and physical-range auditing for bounded morph & animation channels.

Doubles morph deltas and halves matching driver coefficients by an exact power of two across all layers
(including wind mappings) so captures exceeding [0, 1] never silently clip or overflow quantized players.
Pure Python + NumPy; no Blender dependency.
"""

from collections import defaultdict
import hashlib
import json
from math import ceil, frexp, isfinite, log2

import numpy as np

_MAX_DYADIC_EXP = 126


def _pow2_for_peak(peak):
    exp = ceil(log2(max(1.0, float(peak))))
    if exp > _MAX_DYADIC_EXP:
        raise ValueError(f"Channel peak {peak!r} exceeds float32 dyadic exponent limit (2^{_MAX_DYADIC_EXP})")
    return 1 << exp


def guide_digest(guide):
    raw = json.dumps(guide, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_dyadic_scales(samples, guide):
    """Compute exact power-of-two expansion factors per guide row covering all signed active driver samples."""
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim != 2 or not len(arr) or not np.isfinite(arr).all():
        raise ValueError("Driver samples must be a finite 2D numeric array")
    factors = defaultdict(lambda: 1)
    coverage = defaultdict(set)
    for row in guide:
        mult = float(row["multiplier"])
        src = int(row["source"])
        if not isfinite(mult) or mult == 0.0 or not (0 <= src < arr.shape[1]):
            raise ValueError(f"Invalid guide driver row: {row!r}")
        high = max(1.0, float((arr[:, src] * mult).max()))
        factors[src] = max(factors[src], _pow2_for_peak(high))
        coverage[src].add(1 if mult > 0.0 else -1)
    for src, signs in coverage.items():
        if (1 not in signs and np.any(arr[:, src] > 1e-7)) or (-1 not in signs and np.any(arr[:, src] < -1e-7)):
            raise ValueError(f"Driver channel {src} contains an unrepresented sign")
    return [int(factors[int(row["source"])]) for row in guide]


def convert_guide_units(guide, units):
    """Return a copy of ``guide`` with each multiplier divided by its exact power-of-two unit scale."""
    if len(guide) != len(units) or any(type(s) is not int or s < 1 or (s & (s - 1)) != 0 for s in units):
        raise ValueError("Units must be positive powers of two matching guide length")
    return [dict(row, multiplier=float(row["multiplier"]) / float(scale)) for row, scale in zip(guide, units)]


def checked_dyadic_scale(values, factors):
    """Scale a finite float32 stream by power-of-two ``factors`` and verify bit-exact round-trip recovery."""
    v = np.asarray(values, dtype=np.float32)
    if v.dtype != np.float32 or not np.isfinite(v).all():
        raise ValueError("Expected a finite float32 morph or coefficient stream")
    k_f64 = np.asarray(factors, dtype=np.float64)
    if not np.isfinite(k_f64).all() or np.any(k_f64 <= 0.0):
        raise ValueError("Dyadic scale factors must be positive finite powers of two")
    for fv in k_f64.ravel():
        mant, exp = frexp(float(fv))
        if mant != 0.5 or not (-_MAX_DYADIC_EXP <= exp <= _MAX_DYADIC_EXP + 1):
            raise ValueError(f"Non-dyadic or out-of-range scale factor: {fv!r}")
    k = k_f64.astype(np.float32)
    y = v * k
    if not np.isfinite(y).all() or not np.array_equal(y / k, v):
        raise ValueError("Unrepresentable dyadic change of units in float32")
    return y


def unify_channel_layers(guide, deltas, layers, *, wind_guides=None):
    """Unify morph ``deltas`` ``[C, ...]`` and coefficient ``layers`` ``{name: [T, C]}`` onto one dyadic basis.

    Verifies every wind guide matches the original guide before updating it, and checks bit-exact
    reconstruction ``old_coeff @ old_deltas == new_coeff @ new_deltas`` across all frames in chunks.
    Returns ``{guide, guide_hash, scale, deltas, layers, wind_guides, max_reconstruction_err, verified}``.
    """
    n = len(guide)
    d_arr = np.asarray(deltas, dtype=np.float32)
    if d_arr.ndim < 2 or d_arr.shape[0] != n:
        raise ValueError("Morph deltas first axis must match guide length")
    common = [1] * n
    for name, coeff in layers.items():
        c_arr = np.asarray(coeff, dtype=np.float32)
        if c_arr.ndim != 2 or c_arr.shape[1] != n or not np.isfinite(c_arr).all():
            raise ValueError(f"Layer {name!r} must be a finite [T, {n}] float32 array")
        if c_arr.shape[0] == 0:
            continue
        peak = np.maximum(1.0, np.max(np.abs(c_arr), axis=0))
        for i in range(n):
            common[i] = max(common[i], _pow2_for_peak(float(peak[i])))

    changed_guide = convert_guide_units(guide, common)
    g_hash = guide_digest(changed_guide)
    scale_vec = np.asarray(common, dtype=np.float32)
    inv_vec = (1.0 / scale_vec).astype(np.float32)
    delta_shape = (n,) + (1,) * (d_arr.ndim - 1)
    new_deltas = checked_dyadic_scale(d_arr, scale_vec.reshape(delta_shape))

    new_layers = {}
    max_err = 0.0
    flat_old = d_arr.reshape(n, -1)
    flat_new = new_deltas.reshape(n, -1)
    n_cols = flat_old.shape[1]
    for name, coeff in layers.items():
        c_old = np.asarray(coeff, dtype=np.float32)
        c_new = checked_dyadic_scale(c_old, inv_vec[None, :])
        # Exact reconstruction check over ALL frames in memory-bounded (frame x col) tiles.
        if c_old.shape[0] > 0 and n_cols > 0:
            for t0 in range(0, c_old.shape[0], 128):
                t1 = min(c_old.shape[0], t0 + 128)
                co_s, cn_s = c_old[t0:t1], c_new[t0:t1]
                for c0 in range(0, n_cols, 4096):
                    c1 = min(n_cols, c0 + 4096)
                    diff = np.abs((co_s @ flat_old[:, c0:c1]) - (cn_s @ flat_new[:, c0:c1]))
                    err = float(np.max(diff))
                    if err > max_err:
                        max_err = err
        new_layers[name] = c_new

    updated_wind = {}
    for wname, wguide in (wind_guides or {}).items():
        if wguide != guide:
            raise ValueError(f"Wind basis mismatch on {wname!r}")
        updated_wind[wname] = list(changed_guide)

    return {
        "guide": changed_guide,
        "guide_hash": g_hash,
        "scale": common,
        "deltas": new_deltas,
        "layers": new_layers,
        "wind_guides": updated_wind,
        "max_reconstruction_err": max_err,
        "verified": max_err == 0.0,
    }


def audit_morph_channel_ranges(channel_curves, *, morph_deltas=None, min_weight=0.0, max_weight=1.0,
                               max_delta_m=2.0):
    """Audit animated morph weights and target delta magnitudes for silent clamping or quantization overflow."""
    issues = []
    suggested_scales = {}
    for name, values in sorted((channel_curves or {}).items()):
        arr = np.asarray(values, dtype=np.float64).ravel()
        if not len(arr):
            continue
        if not np.isfinite(arr).all():
            issues.append({"code": "NON_FINITE_MORPH_WEIGHT", "channel": str(name), "severity": "error"})
            continue
        lo, hi = float(np.min(arr)), float(np.max(arr))
        abs_peak = max(abs(lo), abs(hi))
        if hi > float(max_weight) + 1e-6 or abs_peak > float(max_weight) + 1e-6:
            scale = _pow2_for_peak(abs_peak / max(float(max_weight), 1e-6))
            suggested_scales[str(name)] = int(scale)
            issues.append({
                "code": "MORPH_WEIGHT_EXCEEDS_RANGE",
                "channel": str(name),
                "severity": "warn",
                "min": round(lo, 5),
                "max": round(hi, 5),
                "limit": float(max_weight),
                "recommended_dyadic_scale": int(scale),
            })
        if lo < float(min_weight) - 1e-6:
            issues.append({
                "code": "MORPH_WEIGHT_BELOW_MIN",
                "channel": str(name),
                "severity": "warn",
                "min": round(lo, 5),
                "limit": float(min_weight),
            })
    for name, deltas in sorted((morph_deltas or {}).items()):
        arr = np.asarray(deltas, dtype=np.float32)
        if not arr.size:
            continue
        if not np.isfinite(arr).all():
            issues.append({"code": "NON_FINITE_MORPH_DELTA", "channel": str(name), "severity": "error"})
            continue
        d3 = arr.reshape(-1, 3)
        mag = float(np.sqrt(np.max(d3[:, 0] * d3[:, 0] + d3[:, 1] * d3[:, 1] + d3[:, 2] * d3[:, 2])))
        if mag > float(max_delta_m):
            issues.append({
                "code": "UNPHYSICAL_MORPH_DELTA",
                "channel": str(name),
                "severity": "warn",
                "max_delta_m": round(mag, 4),
                "limit_m": float(max_delta_m),
            })
    return {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "issues": issues,
        "recommended_dyadic_scales": suggested_scales,
    }
