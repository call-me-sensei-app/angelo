# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room pure-NumPy zero-phase adaptive temporal smoothing for facial performance capture.

Removes high-frequency tracking jitter on stationary facial regions (forehead, brows, cheeks, idle
lids/lips, eye fixation, still head) while keeping fast biological motion crisp with zero phase lag
and exact peak-frame preservation (blinks, single-eye winks, eye saccades, speech plosives, and
head turns/nods).

Zero ``bpy``, zero ``scipy``, zero GPU dependencies: runs identically across macOS, Windows, and
Linux inside host tests, the isolated ``video_capture`` worker, GNM Head Studio, MoCap Doctor, and
Face Capture import/live recording.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any
import zipfile

import numpy as np

from ...gnm_head.model import _SNAKE_TO_OPENXR
from ...gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS, normalize_openxr_name
from .quat import ensure_continuity, q_conj, q_from_matrix, q_mul, q_normalize, q_slerp, q_to_matrix, q_to_rotvec

FACE_SMOOTH_PRESETS = ("NONE", "LIGHT", "ADAPTIVE", "STRONG")
_PRESET_ALIASES = {"OFF": "NONE", "SUBTLE": "LIGHT"}

_PRESET_PARAMS: dict[str, dict[str, float]] = {
    "LIGHT": {"sigma_scale": 0.72, "gate_scale": 0.85, "strength_mult": 0.72},
    "ADAPTIVE": {"sigma_scale": 1.00, "gate_scale": 1.00, "strength_mult": 1.00},
    "STRONG": {"sigma_scale": 1.35, "gate_scale": 1.25, "strength_mult": 1.00},
}

_OXR_INDEX = {nm: i for i, nm in enumerate(OPENXR_68_EXPRESSIONS)}
_MAX_EXTERNAL_NPZ_BYTES = 256 * 1024 * 1024
_MAX_EXTERNAL_NPZ_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
_MAX_EXTERNAL_NPZ_FRAMES = 180_000
_MAX_EXTERNAL_NPZ_WORK = 180_000 * 128

# Semantic channel sets (canonical lowercase tokens without underscores/dots/spaces)
_BLINK_L_PRIMARY = frozenset({
    "eyesclosedl", "eyeblinkleft", "eyeblinkl", "blinkleft", "blinkl",
    "fcleyeclosel", "eyeclosel", "eyecloseleft", "winkl", "winkleft",
    "leyeblink", "leyeclose", "lwink", "ウィンク左",
})
_BLINK_R_PRIMARY = frozenset({
    "eyesclosedr", "eyeblinkright", "eyeblinkr", "blinkright", "blinkr",
    "fcleyecloser", "eyecloser", "eyecloseright", "winkr", "winkright",
    "reyeblink", "reyeclose", "rwink", "ウィンク右",
})
_BLINK_BOTH_PRIMARY = frozenset({
    "blink", "eyesclosed", "eyeblink", "fcleyeclose", "eyeclose", "wink",
    "まばたき", "ウィンク", "ウィンク2", "ウィンク２",
})

_LID_L_TOKENS = frozenset({
    "eyesclosedl", "lidtightenerl", "upperlidraiserl",
    "eyeblinkleft", "eyesquintleft", "eyewideleft",
    "eyeblinkl", "eyesquintl", "eyewidel", "blinkleft", "blinkl",
    "fcleyeclosel", "eyeclosel", "eyecloseleft", "winkl", "winkleft",
    "leyeblink", "leyeclose", "lwink", "ウィンク左",
})
_LID_R_TOKENS = frozenset({
    "eyesclosedr", "lidtightenerr", "upperlidraiserr",
    "eyeblinkright", "eyesquintright", "eyewideright",
    "eyeblinkr", "eyesquintr", "eyewider", "blinkright", "blinkr",
    "fcleyecloser", "eyecloser", "eyecloseright", "winkr", "winkright",
    "reyeblink", "reyeclose", "rwink", "ウィンク右",
})
_GAZE_LID_PREFIXES = ("eyeslook", "eyelook", "lookup", "lookdown", "lookleft", "lookright")
_MOUTH_EXACT = frozenset({
    "aa", "ih", "ou", "ee", "oh", "tongueout",
    "a", "i", "u", "e", "o", "sil", "pp", "ff", "th", "dd", "kk", "ch", "ss", "nn", "rr",
    "あ", "い", "う", "え", "お",
})
_MOUTH_PREFIXES = ("jaw", "lip", "mouth", "tongue", "chinraiser", "fclmth", "vrcv", "viseme", "mth")
_UPPER_FACE_PREFIXES = (
    "brow", "cheek", "nose", "forehead", "frown", "wrinkle", "dimpler",
    "outerbrow", "innerbrow", "fclbrw", "fclall", "fclha", "sneer", "puff",
)


# ---------------------------------------------------------------------------
# Pure-NumPy zero-phase 1D signal primitives (zero SciPy)
# ---------------------------------------------------------------------------

def smoothstep(x: np.ndarray | float) -> np.ndarray | float:
    """Cubic Hermite ramp on ``[0, 1]``."""
    u = np.clip(x, 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def _reflect_indices(length: int, radius: int) -> np.ndarray:
    """Exact mirror-reflection indices matching ``mode='reflect'`` for any ``length >= 2``."""
    if length <= 1:
        return np.zeros(length + 2 * radius, dtype=np.intp)
    period = 2 * (length - 1)
    raw = np.arange(-radius, length + radius, dtype=np.intp) % period
    return np.where(raw < length, raw, period - raw)


def gaussian_smooth_1d(arr: np.ndarray, sigma_frames: float) -> np.ndarray:
    """Zero-phase reflect-padded 1D Gaussian filter along axis 0 (pure NumPy, float64)."""
    x = np.asarray(arr, dtype=np.float64)
    n = int(x.shape[0])
    sig = float(sigma_frames)
    if n < 3 or sig <= 1e-6:
        return x.copy()
    radius = max(1, int(math.ceil(3.0 * sig)))
    offs = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (offs / sig) ** 2)
    kernel /= float(kernel.sum())

    orig_shape = x.shape
    x2 = x.reshape(n, -1)
    idx = _reflect_indices(n, radius)
    padded = x2[idx]
    out = np.zeros_like(x2)
    for k, w in enumerate(kernel):
        if w != 0.0:
            out += w * padded[k: k + n]
    return out.reshape(orig_shape)


def max_dilate_1d(arr: np.ndarray, radius_frames: int) -> np.ndarray:
    """Symmetric 1D morphological maximum dilation along axis 0 with edge clamping."""
    x = np.asarray(arr, dtype=np.float64)
    n = int(x.shape[0])
    r = int(radius_frames)
    if n <= 1 or r <= 0:
        return x.copy()
    orig_shape = x.shape
    x2 = x.reshape(n, -1)
    idx = np.clip(np.arange(-r, n + r, dtype=np.intp), 0, n - 1)
    padded = x2[idx]
    out = padded[0:n].copy()
    for k in range(1, 2 * r + 1):
        np.maximum(out, padded[k: k + n], out=out)
    return out.reshape(orig_shape)


def savgol_1d(arr: np.ndarray, window: int, polyorder: int = 3) -> np.ndarray:
    """Zero-phase local polynomial regression along axis 0 with exact polynomial boundary fits.

    Interior samples use the centered symmetric Savitzky-Golay kernel; start and end boundary
    samples evaluate the fitted local polynomial at the exact boundary offsets so smooth motion
    does not stall or reflect at clip ends.
    """
    x = np.asarray(arr, dtype=np.float64)
    n = int(x.shape[0])
    w = int(window)
    if w % 2 == 0:
        w += 1
    max_odd = n if (n % 2 == 1) else (n - 1)
    w = min(w, max_odd)
    if n < 3 or w < 3:
        return x.copy()
    p = max(1, min(int(polyorder), w - 1))
    half = w // 2

    t = np.arange(-half, half + 1, dtype=np.float64)
    vander = np.vstack([t ** k for k in range(p + 1)]).T  # (w, p+1)
    pinv = np.linalg.pinv(vander)  # (p+1, w)
    center_w = pinv[0]  # polynomial value at t = 0

    orig_shape = x.shape
    x2 = x.reshape(n, -1)
    out = np.empty_like(x2)

    # Interior [half .. n - half - 1]
    n_int = n - 2 * half
    if n_int > 0:
        acc = np.zeros((n_int, x2.shape[1]), dtype=np.float64)
        for k, wk in enumerate(center_w):
            if wk != 0.0:
                acc += wk * x2[k: k + n_int]
        out[half: n - half] = acc

    # Exact polynomial boundary evaluations (preserves linear/cubic travel at clip start/end)
    coeffs_start = pinv @ x2[:w]  # (p+1, C)
    for i in range(half):
        ti = float(i - half)
        basis = np.array([ti ** k for k in range(p + 1)], dtype=np.float64)
        out[i] = basis @ coeffs_start

    coeffs_end = pinv @ x2[n - w:]  # (p+1, C)
    for i in range(half):
        ti = float(i + 1)
        basis = np.array([ti ** k for k in range(p + 1)], dtype=np.float64)
        out[n - half + i] = basis @ coeffs_end

    return out.reshape(orig_shape)


def _smooth_segment_aware(col: np.ndarray, sigma_frames: float, cuts: np.ndarray) -> np.ndarray:
    """Reflect-pad Gaussian smoothing partitioned at abrupt jump edges ``cuts``."""
    x = np.asarray(col, dtype=np.float64)
    if len(cuts) == 0 or x.shape[0] < 3 or sigma_frames <= 1e-6:
        return gaussian_smooth_1d(x, sigma_frames)
    out = np.empty_like(x)
    bounds = np.r_[0, np.asarray(cuts, dtype=np.intp), x.shape[0]]
    for start, stop in zip(bounds[:-1], bounds[1:]):
        if stop <= start:
            continue
        seg = x[start:stop]
        out[start:stop] = gaussian_smooth_1d(seg, sigma_frames) if len(seg) >= 3 else seg
    return out


# ---------------------------------------------------------------------------
# Semantic facial channel classification & jitter telemetry
# ---------------------------------------------------------------------------

def _norm_token(name: str) -> str:
    return "".join(ch for ch in str(name or "").lower() if ch.isalnum())


def classify_face_channel(name: str) -> str:
    """Classify any OpenXR 68, ARKit 52, VRM/VRoid/VRChat/MMD, or custom facial shape key by motion group.

    Returns one of ``"BLINK_L"``, ``"BLINK_R"``, ``"BLINK_BOTH"``, ``"GAZE_LID"``,
    ``"MOUTH"``, ``"UPPER_FACE"``, or ``"GENERIC"``.
    """
    raw = str(name or "").strip()
    oxr = normalize_openxr_name(raw) or _SNAKE_TO_OPENXR.get(raw.lower())
    tok = _norm_token(oxr or raw)
    if not tok:
        return "GENERIC"
    if tok in _BLINK_BOTH_PRIMARY:
        return "BLINK_BOTH"
    if tok in _LID_L_TOKENS:
        return "BLINK_L"
    if tok in _LID_R_TOKENS:
        return "BLINK_R"
    if tok.startswith(_GAZE_LID_PREFIXES):
        return "GAZE_LID"
    if tok in _MOUTH_EXACT or tok.startswith(_MOUTH_PREFIXES):
        return "MOUTH"
    if any(k in tok for k in ("blink", "eyelid", "eyesclosed", "eyeclose", "wink", "まばたき", "ウィンク")):
        if tok.endswith(("l", "left", "左")) or tok.startswith(("leye", "lwink")):
            return "BLINK_L"
        if tok.endswith(("r", "right", "右")) or tok.startswith(("reye", "rwink")):
            return "BLINK_R"
        return "BLINK_BOTH"
    if tok.startswith(_UPPER_FACE_PREFIXES) or any(k in tok for k in ("forehead", "brow", "cheek", "nose", "squint", "wrinkle")) or (oxr is not None):
        return "UPPER_FACE"
    return "GENERIC"


def _is_primary_blink(name: str) -> str | None:
    raw = str(name or "").strip()
    tok = _norm_token(normalize_openxr_name(raw) or _SNAKE_TO_OPENXR.get(raw.lower()) or raw)
    if tok in _BLINK_L_PRIMARY:
        return "L"
    if tok in _BLINK_R_PRIMARY:
        return "R"
    if tok in _BLINK_BOTH_PRIMARY:
        return "BOTH"
    if any(k in tok for k in ("blink", "eyesclosed", "eyeclose", "wink", "まばたき", "ウィンク")):
        if "squint" in tok or "wide" in tok or "look" in tok:
            return None
        if tok.endswith(("l", "left", "左")) or tok.startswith(("leye", "lwink")):
            return "L"
        if tok.endswith(("r", "right", "右")) or tok.startswith(("reye", "rwink")):
            return "R"
        return "BOTH"
    return None


def _noise_rms_2nd_diff(arr: np.ndarray) -> float:
    """MAD-robust white-noise std estimator from 2nd temporal differences (immune to crisp blink spikes)."""
    x = np.asarray(arr, dtype=np.float64)
    if x.shape[0] < 3 or x.size == 0:
        return 0.0
    d2 = np.abs(x[:-2] - 2.0 * x[1:-1] + x[2:])
    # Universal Donoho-Johnstone MAD estimator: median(|d2|) / (0.67448975 * sqrt(6))
    return float(np.median(d2) / (0.67448975 * math.sqrt(6.0)))


def _channel_bucket_key(name: str) -> str:
    grp = classify_face_channel(name)
    if grp in ("BLINK_L", "BLINK_R", "BLINK_BOTH"):
        return "blink"
    if grp == "MOUTH":
        return "mouth"
    if grp == "GAZE_LID":
        return "gaze_lid"
    if grp == "GENERIC":
        return "generic"
    return "upper_face"


def _measure_with_active_set(
    curves: dict[str, np.ndarray],
    active_names: set[str] | None = None,
) -> tuple[dict[str, Any], set[str]]:
    if not curves:
        return {
            "jitter_rms": 0.0,
            "frame_count": 0,
            "channel_count": 0,
            "by_group": {"blink": 0.0, "mouth": 0.0, "upper_face": 0.0, "gaze_lid": 0.0, "generic": 0.0},
        }, set()

    buckets: dict[str, list[tuple[str, np.ndarray]]] = {
        "blink": [], "mouth": [], "upper_face": [], "gaze_lid": [], "generic": [],
    }
    all_cols: list[tuple[str, np.ndarray]] = []
    n_frames = 0
    detected_active: set[str] = set()

    for name, vals in curves.items():
        v = np.nan_to_num(np.asarray(vals, dtype=np.float64).ravel(), nan=0.0, posinf=1.0, neginf=0.0)
        if len(v) == 0:
            continue
        n_frames = max(n_frames, len(v))
        all_cols.append((name, v))
        buckets[_channel_bucket_key(name)].append((name, v))
        if len(v) >= 3:
            s = _noise_rms_2nd_diff(v)
            if s > 0.0 or float(np.max(np.abs(v - v[0]))) > 1e-9:
                detected_active.add(name)

    use_active = detected_active if active_names is None else active_names

    def _bucket_rms(cols: list[tuple[str, np.ndarray]]) -> float:
        sigmas = [_noise_rms_2nd_diff(c) for nm, c in cols if len(c) >= 3 and nm in use_active]
        if not sigmas:
            return 0.0
        arr_s = np.asarray(sigmas, dtype=np.float64)
        return float(np.sqrt(np.mean(arr_s * arr_s)))

    return {
        "jitter_rms": round(_bucket_rms(all_cols), 6) + 0.0,
        "frame_count": int(n_frames),
        "channel_count": len(all_cols),
        "by_group": {k: round(_bucket_rms(v), 6) + 0.0 for k, v in buckets.items()},
    }, use_active


def measure_face_jitter(curves: dict[str, np.ndarray]) -> dict[str, Any]:
    """Measure high-frequency jitter (MAD-robust noise-equivalent RMS) overall and per facial region."""
    res, _ = _measure_with_active_set(curves, None)
    return res


def _detect_blink_plateaus(arr: np.ndarray, *, min_val: float = 0.35, tol: float = 1e-4) -> list[tuple[int, int, float]]:
    """Detect contiguous local-maximum blink plateaus ``(t0, t1, peak_val)`` (handles 1-frame and flat-top blinks)."""
    n = len(arr)
    if n < 3:
        return []
    events: list[tuple[int, int, float]] = []
    i = 0
    while i < n:
        v = float(arr[i])
        if v < min_val:
            i += 1
            continue
        j = i
        while j + 1 < n and abs(float(arr[j + 1]) - v) <= tol:
            j += 1
        left_ok = (i == 0 and v >= 0.50 and j + 1 < n and (v - float(arr[j + 1])) >= 0.15) or (
            i > 0 and float(arr[i - 1]) < v - tol
        )
        right_ok = (j == n - 1 and v >= 0.50 and i > 0 and (v - float(arr[i - 1])) >= 0.15) or (
            j + 1 < n and float(arr[j + 1]) < v - tol
        )
        if left_ok and right_ok:
            lo = max(0, i - 2)
            hi = min(n, j + 3)
            if v >= float(np.max(arr[lo:hi])) - 1e-9:
                events.append((i, j, v))
        i = j + 1
    return events


def _count_preserved_blink_peaks(
    raw_curves: dict[str, np.ndarray],
    clean_curves: dict[str, np.ndarray],
) -> tuple[int, int, int]:
    """Return ``(total_blink_peaks, preserved_peaks, max_peak_drift_frames)`` across primary blink channels."""
    total = 0
    preserved = 0
    max_drift = 0
    for name, raw_v in raw_curves.items():
        if _is_primary_blink(name) is None or name not in clean_curves:
            continue
        r = np.nan_to_num(np.asarray(raw_v, dtype=np.float64).ravel(), nan=0.0)
        c = np.nan_to_num(np.asarray(clean_curves[name], dtype=np.float64).ravel(), nan=0.0)
        if len(r) < 3 or len(c) != len(r):
            continue
        for t0, t1, r_peak in _detect_blink_plateaus(r):
            total += 1
            lo = max(0, t0 - 2)
            hi = min(len(r), t1 + 3)
            c_win = c[lo:hi]
            c_win_max = float(np.max(c_win))
            c_plat_max = float(np.max(c[t0: t1 + 1]))
            # Every index in the neighborhood achieving the cleaned maximum (handles flat-top ties cleanly)
            best_idxs = [lo + int(k) for k in np.flatnonzero(c_win >= c_win_max - 1e-6)]
            if any(t0 <= idx <= t1 for idx in best_idxs):
                drift = 0
            else:
                drift = min(min(abs(idx - t0), abs(idx - t1)) for idx in best_idxs) if best_idxs else 0
            max_drift = max(max_drift, int(drift))
            if drift == 0 and c_plat_max >= 0.92 * r_peak:
                preserved += 1
    return total, preserved, max_drift


def compare_face_jitter(raw_curves: dict[str, np.ndarray], clean_curves: dict[str, np.ndarray]) -> dict[str, Any]:
    """Compare raw vs stabilized facial curves over identical active-channel masks."""
    m_before, active_set = _measure_with_active_set(raw_curves, None)
    m_after, _ = _measure_with_active_set(clean_curves, active_set)
    jb = float(m_before["jitter_rms"])
    ja = float(m_after["jitter_rms"])
    red_pct = (100.0 * (jb - ja) / jb) if jb > 1e-9 else 0.0

    diffs = []
    for k, rv in raw_curves.items():
        if k in clean_curves:
            a = np.nan_to_num(np.asarray(rv, dtype=np.float64).ravel(), nan=0.0)
            b = np.nan_to_num(np.asarray(clean_curves[k], dtype=np.float64).ravel(), nan=0.0)
            if len(a) == len(b) and len(a) > 0:
                diffs.append(np.abs(b - a))
    if diffs:
        all_d = np.concatenate(diffs)
        p98 = float(np.percentile(all_d, 98))
        max_d = float(np.max(all_d))
    else:
        p98 = 0.0
        max_d = 0.0

    b_tot, b_kept, b_drift = _count_preserved_blink_peaks(raw_curves, clean_curves)
    return {
        "jitter_before": round(jb, 6) + 0.0,
        "jitter_after": round(ja, 6) + 0.0,
        "jitter_reduction_pct": round(red_pct, 2) + 0.0,
        "by_group_before": m_before["by_group"],
        "by_group_after": m_after["by_group"],
        "p98_delta": round(p98, 5) + 0.0,
        "max_delta": round(max_d, 5) + 0.0,
        "blink_peaks_total": int(b_tot),
        "blink_peaks_preserved": int(b_kept),
        "max_blink_peak_drift_frames": int(b_drift),
        "frame_count": int(m_before["frame_count"]),
        "channel_count": int(m_before["channel_count"]),
    }


# ---------------------------------------------------------------------------
# Adaptive zero-phase blendshape stabilizer
# ---------------------------------------------------------------------------

def _resolve_preset(preset: str | None, *, strict: bool = True) -> tuple[str, dict[str, float] | None]:
    raw = "ADAPTIVE" if preset is None or str(preset).strip() == "" else str(preset).strip().upper()
    key = _PRESET_ALIASES.get(raw, raw)
    if key == "NONE":
        return "NONE", None
    if key not in _PRESET_PARAMS:
        if strict:
            raise ValueError(
                f"Unknown face smoothing preset {preset!r}; expected one of {', '.join(FACE_SMOOTH_PRESETS)}"
            )
        key = "ADAPTIVE"
    return key, _PRESET_PARAMS[key]


def _repair_short_dropouts_1d(col: np.ndarray, conf: np.ndarray, max_gap: int) -> np.ndarray:
    """Linearly bridge isolated low-confidence dropout runs (``conf < 0.05``) up to ``max_gap`` frames."""
    n = len(col)
    if n < 3 or len(conf) < n:
        return col
    valid = conf[:n] >= 0.05
    if np.all(valid) or not np.any(valid):
        return col
    out = col.copy()
    i = 0
    while i < n:
        if valid[i]:
            i += 1
            continue
        j = i
        while j < n and not valid[j]:
            j += 1
        gap = j - i
        if 0 < gap <= max_gap and i > 0 and j < n and conf[i - 1] >= 0.25 and conf[j] >= 0.25:
            t_seg = np.linspace(0.0, 1.0, gap + 2, dtype=np.float64)[1:-1]
            out[i:j] = col[i - 1] * (1.0 - t_seg) + col[j] * t_seg
        i = j
    return out


def _physical_velocity_1d(
    col: np.ndarray,
    rate: float,
    conf: np.ndarray | None = None,
    *,
    pre_sigma: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """FPS-invariant physical velocity (units: change per 33.3 ms / 30fps-frame).

    Uses a physical time stride ``lag = max(1, round(fps / 30))`` on an optionally pre-filtered
    probe so independent per-frame sensor noise does NOT amplify at 60/120 fps while fast physical
    blinks and speech bursts retain full velocity response.
    """
    n = len(col)
    if n < 2:
        return np.zeros(max(0, n - 1), dtype=np.float64), np.zeros(n, dtype=np.float64)
    probe = gaussian_smooth_1d(col, pre_sigma) if (pre_sigma > 1e-6 and n >= 3) else col
    lag = max(1, min(n - 1, int(round(rate))))
    dt_30 = float(lag) / max(1e-6, rate)  # physical stride in 30fps-frame units (~1.0 at 30/60/120 fps)

    d_raw = np.abs(np.diff(col))
    d_lag = np.abs(probe[lag:] - probe[:-lag]) / max(1e-6, dt_30)
    if conf is not None and len(conf) >= n:
        c_raw = np.clip(np.minimum(conf[: n - 1], conf[1:n]) / 0.25, 0.0, 1.0)
        d_raw = d_raw * c_raw
        c_lag = np.clip(np.minimum(conf[: n - lag], conf[lag:n]) / 0.25, 0.0, 1.0)
        d_lag = d_lag * c_lag

    vel = np.zeros(n, dtype=np.float64)
    vel[: n - lag] = np.maximum(vel[: n - lag], d_lag)
    vel[lag:] = np.maximum(vel[lag:], d_lag)
    return d_raw, vel


def _detect_step_cuts_1d(col: np.ndarray, d_raw: np.ndarray, rate: float, amp_thresh: float) -> np.ndarray:
    """Detect genuine step discontinuities / shot cuts without firing on high-FPS alternating chatter."""
    n = len(col)
    if n < 4:
        return np.zeros(0, dtype=np.intp)
    cands = np.flatnonzero(d_raw > amp_thresh) + 1
    if len(cands) == 0:
        return cands
    w = max(2, int(round(rate)))
    confirmed = []
    for idx in cands:
        i = int(idx)
        pre = col[max(0, i - w): i]
        post = col[i: min(n, i + w)]
        if len(pre) == 0 or len(post) == 0:
            continue
        if abs(float(np.mean(post)) - float(np.mean(pre))) > 0.65 * amp_thresh:
            confirmed.append(i)
    return np.asarray(confirmed, dtype=np.intp)


def stabilize_face_curves(
    curves: dict[str, np.ndarray],
    *,
    fps: float = 30.0,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
    confidence: np.ndarray | None = None,
    clamp_unit: bool = True,
    channel_bounds: dict[str, tuple[float, float]] | None = None,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Stabilize a dictionary of facial blendshape curves with zero-phase region-adaptive smoothing.

    Returns ``(stabilized_curves, telemetry)``.
    """
    eff_preset, cfg = _resolve_preset(preset, strict=True)
    st = float(np.clip(float(strength), 0.0, 1.0))

    raw_in: dict[str, np.ndarray] = {}
    for k, v in (curves or {}).items():
        raw_in[k] = np.asarray(v, dtype=np.float64).ravel()

    # True zero-mutation bypass for NONE or zero strength (never clamps or rewrites custom bounds)
    if not raw_in or eff_preset == "NONE" or cfg is None or st <= 1e-6:
        stats = compare_face_jitter(raw_in, raw_in)
        stats["preset"] = "NONE" if (eff_preset == "NONE" or st <= 1e-6) else eff_preset
        stats["strength"] = st
        return {k: v.copy() for k, v in raw_in.items()}, stats

    rate = float(np.clip(float(fps) / 30.0, 1.0 / 30.0, 8.0))
    s_scale = cfg["sigma_scale"]
    g_scale = cfg["gate_scale"]
    eff_s = float(np.clip(st * cfg["strength_mult"], 0.0, 1.0))
    dilate_r = max(1, int(round(1.0 * rate)))
    max_drop_gap = max(3, int(round(4.0 * rate)))

    c_arr_common = None
    n_lengths = {len(v) for v in raw_in.values()}
    same_len = len(n_lengths) == 1
    n_common = next(iter(n_lengths)) if same_len else 0
    if confidence is not None and same_len and n_common >= 2:
        c_arr_common = np.clip(np.nan_to_num(np.asarray(confidence, dtype=np.float64).ravel(), nan=0.0), 0.0, 1.0)
        if len(c_arr_common) < n_common:
            c_arr_common = None

    clean_in: dict[str, np.ndarray] = {}
    repaired_in: dict[str, np.ndarray] = {}
    for k, arr in raw_in.items():
        lo_b, hi_b = (0.0, 1.0)
        if channel_bounds and k in channel_bounds:
            lo_b, hi_b = float(channel_bounds[k][0]), float(channel_bounds[k][1])
            a = np.clip(np.nan_to_num(arr, nan=0.0, posinf=hi_b, neginf=lo_b), lo_b, hi_b)
        elif clamp_unit:
            a = np.clip(np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
        else:
            a = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
        clean_in[k] = a
        if c_arr_common is not None and len(a) == n_common:
            repaired_in[k] = _repair_short_dropouts_1d(a, c_arr_common, max_drop_gap)
        else:
            repaired_in[k] = a

    # Group channels & precompute FPS-invariant velocities
    groups: dict[str, str] = {k: classify_face_channel(k) for k in clean_in}
    # Light pre-filter for blink/gaze velocity ONLY above 30 fps so high-fps noise stays suppressed
    blink_pre_sigma = 0.40 * max(0.0, rate - 1.0) if rate > 1.25 else 0.0
    coh_pre_sigma = 0.65 * rate

    diffs: dict[str, np.ndarray] = {}
    vels_fast: dict[str, np.ndarray] = {}
    vels_coh: dict[str, np.ndarray] = {}
    for k, col in repaired_in.items():
        if len(col) < 3:
            continue
        cf = c_arr_common if (c_arr_common is not None and len(col) == n_common) else None
        d_raw, v_fast = _physical_velocity_1d(col, rate, cf, pre_sigma=blink_pre_sigma)
        _, v_coh = _physical_velocity_1d(col, rate, cf, pre_sigma=coh_pre_sigma)
        diffs[k] = d_raw
        vels_fast[k] = v_fast
        vels_coh[k] = v_coh

    # Compute coupled regional activity envelopes when channels share a common timeline
    blink_l_vel = np.zeros(n_common, dtype=np.float64) if same_len and n_common >= 3 else None
    blink_r_vel = np.zeros(n_common, dtype=np.float64) if same_len and n_common >= 3 else None
    mouth_vel_list: list[np.ndarray] = []

    if same_len and n_common >= 3:
        for k, grp in groups.items():
            if k not in vels_fast:
                continue
            pblink = _is_primary_blink(k)
            if pblink == "L" or (grp == "BLINK_L" and blink_l_vel is not None):
                np.maximum(blink_l_vel, vels_fast[k], out=blink_l_vel)
            if pblink == "R" or (grp == "BLINK_R" and blink_r_vel is not None):
                np.maximum(blink_r_vel, vels_fast[k], out=blink_r_vel)
            if pblink == "BOTH":
                if blink_l_vel is not None:
                    np.maximum(blink_l_vel, vels_fast[k], out=blink_l_vel)
                if blink_r_vel is not None:
                    np.maximum(blink_r_vel, vels_fast[k], out=blink_r_vel)
            if grp == "MOUTH":
                mouth_vel_list.append(vels_coh[k])

    mouth_group_vel = None
    if mouth_vel_list and same_len and n_common >= 3:
        m_stack = np.stack(mouth_vel_list, axis=1)
        mouth_group_vel = np.percentile(m_stack, 85.0, axis=1) if m_stack.shape[1] > 3 else np.max(m_stack, axis=1)

    out_curves: dict[str, np.ndarray] = {}
    for k, col in repaired_in.items():
        if len(col) < 3:
            out_curves[k] = col.copy()
            continue
        grp = groups[k]
        d_raw = diffs[k]
        vel_fast = vels_fast[k]
        vel_coh = vels_coh[k]

        if grp in ("BLINK_L", "BLINK_R", "BLINK_BOTH"):
            if grp == "BLINK_L" and blink_l_vel is not None:
                vel = np.maximum(vel_fast, blink_l_vel)
            elif grp == "BLINK_R" and blink_r_vel is not None:
                vel = np.maximum(vel_fast, blink_r_vel)
            elif blink_l_vel is not None and blink_r_vel is not None:
                vel = np.maximum(vel_fast, np.maximum(blink_l_vel, blink_r_vel))
            else:
                vel = vel_fast
            low = 0.045 * g_scale
            high = 0.135 * g_scale
            sigma = 1.60 * s_scale * rate
            cuts = _detect_step_cuts_1d(col, d_raw, rate, 0.35)
            gate = max_dilate_1d(smoothstep((vel - low) / max(1e-6, high - low)), dilate_r)
        elif grp == "GAZE_LID":
            vel = vel_fast
            low = 0.050 * g_scale
            high = 0.145 * g_scale
            sigma = 1.60 * s_scale * rate
            cuts = _detect_step_cuts_1d(col, d_raw, rate, 0.35)
            gate = max_dilate_1d(smoothstep((vel - low) / max(1e-6, high - low)), dilate_r)
        elif grp == "MOUTH":
            vel = np.maximum(vel_coh, mouth_group_vel) if mouth_group_vel is not None else vel_coh
            low = 0.035 * g_scale
            high = 0.115 * g_scale
            sigma = 1.55 * s_scale * rate
            cuts = _detect_step_cuts_1d(col, d_raw, rate, 0.40)
            gate_raw = max_dilate_1d(smoothstep((vel - low) / max(1e-6, high - low)), dilate_r)
            gate = np.maximum(gate_raw, gaussian_smooth_1d(gate_raw, 0.55 * rate))
        elif grp == "GENERIC":
            vel = vel_coh
            low = 0.040 * g_scale
            high = 0.125 * g_scale
            sigma = 1.65 * s_scale * rate
            cuts = _detect_step_cuts_1d(col, d_raw, rate, 0.45)
            gate_raw = max_dilate_1d(smoothstep((vel - low) / max(1e-6, high - low)), dilate_r)
            gate = np.maximum(gate_raw, gaussian_smooth_1d(gate_raw, 0.60 * rate))
        else:  # UPPER_FACE (brows, cheeks, nose, forehead)
            vel = vel_coh
            low = 0.040 * g_scale
            high = 0.125 * g_scale
            sigma = 1.85 * s_scale * rate
            cuts = _detect_step_cuts_1d(col, d_raw, rate, 0.45)
            gate_raw = max_dilate_1d(smoothstep((vel - low) / max(1e-6, high - low)), dilate_r)
            gate = np.maximum(gate_raw, gaussian_smooth_1d(gate_raw, 0.70 * rate))

        gate = np.clip(gate, 0.0, 1.0)
        filtered = _smooth_segment_aware(col, sigma, cuts)
        blended = filtered * (1.0 - gate) + col * gate
        res = col + eff_s * (blended - col)
        if channel_bounds and k in channel_bounds:
            lo_b, hi_b = float(channel_bounds[k][0]), float(channel_bounds[k][1])
            res = np.clip(res, lo_b, hi_b)
        elif clamp_unit:
            res = np.clip(res, 0.0, 1.0)
        out_curves[k] = np.nan_to_num(res, nan=0.0, posinf=1.0, neginf=0.0)

    stats = compare_face_jitter(clean_in, out_curves)
    stats["preset"] = eff_preset
    stats["strength"] = st
    return out_curves, stats


def stabilize_openxr68(
    oxr68: np.ndarray,
    *,
    fps: float = 30.0,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
    confidence: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Stabilize a ``(T, 68)`` OpenXR-68 expression array using region-adaptive zero-phase smoothing."""
    arr = np.asarray(oxr68, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[1] != 68:
        raise ValueError(f"Expected OpenXR-68 array of shape (T, 68), got {arr.shape}")
    in_map = {OPENXR_68_EXPRESSIONS[j]: arr[:, j].astype(np.float64) for j in range(68)}
    out_map, stats = stabilize_face_curves(
        in_map, fps=fps, preset=preset, strength=strength, confidence=confidence, clamp_unit=True,
    )
    out = np.empty_like(arr, dtype=np.float32)
    for j, nm in enumerate(OPENXR_68_EXPRESSIONS):
        out[:, j] = out_map[nm].astype(np.float32)
    return out, stats


# ---------------------------------------------------------------------------
# Saccade-preserving eye gaze & activity-gated head rotation stabilizers
# ---------------------------------------------------------------------------

def stabilize_gaze_rad(
    gaze_yaw_pitch: np.ndarray,
    *,
    fps: float = 30.0,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
    confidence: np.ndarray | None = None,
) -> np.ndarray:
    """Saccade-preserving zero-phase gaze stabilizer for ``(T, 2, 2)`` ``[eye, (yaw, pitch)]`` radians."""
    orig_arr = np.asarray(gaze_yaw_pitch)
    orig_dtype = orig_arr.dtype
    eff_preset, cfg = _resolve_preset(preset, strict=True)
    st = float(np.clip(float(strength), 0.0, 1.0))
    g = np.nan_to_num(np.asarray(orig_arr, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    if g.ndim != 3 or g.shape[1:] != (2, 2) or g.shape[0] < 3 or eff_preset == "NONE" or cfg is None or st <= 1e-6:
        return g.astype(orig_dtype if orig_dtype.kind == "f" else np.float32, copy=True)

    n = int(g.shape[0])
    rate = float(np.clip(float(fps) / 30.0, 1.0 / 30.0, 8.0))
    s_scale = cfg["sigma_scale"]
    g_scale = cfg["gate_scale"]
    eff_s = float(np.clip(st * cfg["strength_mult"], 0.0, 1.0))
    dilate_r = max(1, int(round(1.0 * rate)))
    sigma = 2.0 * s_scale * rate
    lag = max(1, min(n - 1, int(round(rate))))
    dt_30 = float(lag) / max(1e-6, rate)
    w_cut = max(2, int(round(rate)))

    c_arr = None
    if confidence is not None:
        ca = np.clip(np.nan_to_num(np.asarray(confidence, dtype=np.float64).ravel(), nan=0.0), 0.0, 1.0)
        if len(ca) >= n:
            c_arr = ca[:n]

    out = g.copy()
    low_deg = 0.90 * g_scale
    high_deg = 2.40 * g_scale
    # Coherent probe suppresses per-frame fixation noise across 24..120 fps while tracking >= 3 deg saccades
    probe_sigma = 0.48 * rate
    for ei in range(2):
        eye_xy = g[:, ei, :]
        if c_arr is not None:
            eye_xy = np.column_stack([
                _repair_short_dropouts_1d(eye_xy[:, 0], c_arr, max(3, int(round(4.0 * rate)))),
                _repair_short_dropouts_1d(eye_xy[:, 1], c_arr, max(3, int(round(4.0 * rate)))),
            ])
        probe = gaussian_smooth_1d(eye_xy, probe_sigma)
        step_coh = np.rad2deg(np.linalg.norm(probe[lag:] - probe[:-lag], axis=-1)) / max(1e-6, dt_30)
        step_raw = np.rad2deg(np.linalg.norm(np.diff(eye_xy, axis=0), axis=-1))
        if c_arr is not None:
            c_lag = np.clip(np.minimum(c_arr[: n - lag], c_arr[lag:n]) / 0.25, 0.0, 1.0)
            step_coh = step_coh * c_lag
            c_raw = np.clip(np.minimum(c_arr[: n - 1], c_arr[1:n]) / 0.25, 0.0, 1.0)
            step_raw = step_raw * c_raw

        vel_deg = np.zeros(n, dtype=np.float64)
        vel_deg[: n - lag] = np.maximum(vel_deg[: n - lag], step_coh)
        vel_deg[lag:] = np.maximum(vel_deg[lag:], step_coh)

        # True saccade/shot jump cuts require physical jump > 5 deg sustained across w_cut frames
        cut_cands = np.flatnonzero(step_raw > 5.0) + 1
        cuts_list = []
        for idx in cut_cands:
            ci = int(idx)
            pre = np.mean(eye_xy[max(0, ci - w_cut): ci], axis=0)
            post = np.mean(eye_xy[ci: min(n, ci + w_cut)], axis=0)
            if float(np.rad2deg(np.linalg.norm(post - pre))) > 3.5:
                cuts_list.append(ci)
        cuts = np.asarray(cuts_list, dtype=np.intp)

        gate = max_dilate_1d(smoothstep((vel_deg - low_deg) / max(1e-6, high_deg - low_deg)), dilate_r)
        gate = np.clip(gate, 0.0, 1.0)[:, None]
        filt = _smooth_segment_aware(eye_xy, sigma, cuts)
        blended = filt * (1.0 - gate) + eye_xy * gate
        out[:, ei, :] = eye_xy + eff_s * (blended - eye_xy)

    return out.astype(orig_dtype if orig_dtype.kind == "f" else np.float32)


def _detect_quat_cuts(q_unit: np.ndarray, rate: float, deg_thresh: float) -> np.ndarray:
    """Detect genuine rotation shot cuts / saccades (> ``deg_thresh`` sustained across ``w`` frames)."""
    n = len(q_unit)
    if n < 4:
        return np.zeros(0, dtype=np.intp)
    rel = q_mul(q_conj(q_unit[:-1]), q_unit[1:])
    step_deg = np.rad2deg(np.linalg.norm(q_to_rotvec(rel), axis=-1))
    cands = np.flatnonzero(step_deg > deg_thresh) + 1
    if len(cands) == 0:
        return cands
    w = max(2, int(round(rate)))
    confirmed = []
    for idx in cands:
        ci = int(idx)
        q_pre = q_normalize(np.mean(q_unit[max(0, ci - w): ci], axis=0))
        q_post = q_normalize(np.mean(q_unit[ci: min(n, ci + w)], axis=0))
        ang = float(np.rad2deg(np.linalg.norm(q_to_rotvec(q_mul(q_conj(q_pre), q_post)))))
        if ang > 0.65 * deg_thresh:
            confirmed.append(ci)
    return np.asarray(confirmed, dtype=np.intp)


def stabilize_head_quaternions(
    quats_wxyz: np.ndarray,
    *,
    fps: float = 30.0,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
    valid: np.ndarray | None = None,
) -> np.ndarray:
    """Activity-gated zero-phase head rotation stabilizer on unit quaternions ``(T, 4)`` (wxyz).

    Establishes hemisphere continuity strictly on valid observations before shortest-arc SLERP gap
    interpolation, partitions genuine shot cuts / long dropouts, and blends still-head Gaussian
    damping with exact-boundary cubic Savitzky-Golay tracking.
    """
    q_in = np.asarray(quats_wxyz, dtype=np.float64)
    if q_in.ndim != 2 or q_in.shape[1] != 4:
        raise ValueError(f"Expected head quaternions of shape (T, 4), got {q_in.shape}")
    eff_preset, cfg = _resolve_preset(preset, strict=True)
    st = float(np.clip(float(strength), 0.0, 1.0))
    n = int(q_in.shape[0])
    if n == 0:
        return q_in.copy()
    if n < 3 or eff_preset == "NONE" or cfg is None or st <= 1e-6:
        return ensure_continuity(q_normalize(q_in))

    rate = float(np.clip(float(fps) / 30.0, 1.0 / 30.0, 8.0))
    s_scale = cfg["sigma_scale"]
    g_scale = cfg["gate_scale"]
    eff_s = float(np.clip(st * cfg["strength_mult"], 0.0, 1.0))
    long_gap_thresh = max(12, int(round(12.0 * rate)))

    # 1. Valid-first hemisphere continuity + shortest-arc SLERP across dropout gaps
    extra_cuts: list[int] = []
    if valid is not None:
        v_mask = np.asarray(valid, dtype=bool).ravel()[:n]
        if len(v_mask) == n and np.any(v_mask) and not np.all(v_mask):
            idx_v = np.flatnonzero(v_mask)
            q_v = ensure_continuity(q_normalize(q_in[idx_v]))
            q_work = np.empty((n, 4), dtype=np.float64)
            q_work[: idx_v[0] + 1] = q_v[0]
            q_work[idx_v[-1]:] = q_v[-1]
            for gi in range(len(idx_v) - 1):
                a = int(idx_v[gi])
                b = int(idx_v[gi + 1])
                q_work[a] = q_v[gi]
                gap = b - a - 1
                if gap > 0:
                    alphas = np.linspace(0.0, 1.0, gap + 2, dtype=np.float64)[1:-1]
                    qa = np.broadcast_to(q_v[gi], (gap, 4))
                    qb = np.broadcast_to(q_v[gi + 1], (gap, 4))
                    q_work[a + 1: b] = q_slerp(qa, qb, alphas)
                    if gap > long_gap_thresh:
                        extra_cuts.append(a + 1)
                        extra_cuts.append(b)
            q_work = ensure_continuity(q_normalize(q_work))
        else:
            q_work = ensure_continuity(q_normalize(q_in))
    else:
        q_work = ensure_continuity(q_normalize(q_in))

    # 2. Partition at genuine head-rotation shot cuts (> 25 deg sustained) + long dropouts
    shot_cuts = _detect_quat_cuts(q_work, rate, 25.0)
    all_cuts = sorted({int(c) for c in shot_cuts.tolist() + extra_cuts if 0 < int(c) < n})
    bounds = [0] + all_cuts + [n]

    q_out = np.empty_like(q_work)
    for start, stop in zip(bounds[:-1], bounds[1:]):
        seg = ensure_continuity(q_normalize(q_work[start:stop]))
        seg_n = len(seg)
        if seg_n < 3:
            q_out[start:stop] = seg
            continue

        # Smooth angular speed (deg/s) on coherent probe
        q_probe = ensure_continuity(q_normalize(gaussian_smooth_1d(seg, 1.25 * rate)))
        rel_q = q_mul(q_conj(q_probe[:-1]), q_probe[1:])
        ang_deg_s = np.rad2deg(np.linalg.norm(q_to_rotvec(rel_q), axis=-1)) * float(max(1.0, fps))
        speed_deg_s = np.maximum(np.r_[ang_deg_s, 0.0], np.r_[0.0, ang_deg_s])

        low_dps = 7.0 * g_scale
        high_dps = 22.0 * g_scale
        act_raw = smoothstep((speed_deg_s - low_dps) / max(1e-6, high_dps - low_dps))
        act_hold = max_dilate_1d(act_raw, max(1, int(round(2.0 * rate))))
        w_track = np.clip(gaussian_smooth_1d(act_hold, 1.0 * rate), 0.0, 1.0)

        q_still = ensure_continuity(q_normalize(gaussian_smooth_1d(seg, 2.30 * s_scale * rate)))

        win = max(5, 2 * int(round(3.5 * rate)) + 1)
        max_odd = seg_n if (seg_n % 2 == 1) else (seg_n - 1)
        win = min(win, max_odd)
        if win >= 5:
            q_track = ensure_continuity(q_normalize(savgol_1d(seg, win, 3)))
        else:
            q_track = seg.copy()

        q_blend = q_slerp(q_still, q_track, w_track)
        q_out[start:stop] = q_slerp(seg, q_blend, eff_s) if eff_s < 1.0 else q_blend

    return ensure_continuity(q_normalize(q_out))


def stabilize_eye_quaternions(
    quats_wxyz: np.ndarray,
    *,
    fps: float = 30.0,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
) -> np.ndarray:
    """Saccade-preserving zero-phase stabilizer for eye-bone unit quaternions ``(T, 4)`` (wxyz).

    Smooths micro-jitter during gaze fixation across 24..120 fps while preserving abrupt saccade jumps.
    """
    q_in = np.asarray(quats_wxyz, dtype=np.float64)
    if q_in.ndim != 2 or q_in.shape[1] != 4:
        raise ValueError(f"Expected eye quaternions of shape (T, 4), got {q_in.shape}")
    eff_preset, cfg = _resolve_preset(preset, strict=True)
    st = float(np.clip(float(strength), 0.0, 1.0))
    n = int(q_in.shape[0])
    if n == 0:
        return q_in.copy()
    q = ensure_continuity(q_normalize(q_in))
    if n < 3 or eff_preset == "NONE" or cfg is None or st <= 1e-6:
        return q

    rate = float(np.clip(float(fps) / 30.0, 1.0 / 30.0, 8.0))
    s_scale = cfg["sigma_scale"]
    g_scale = cfg["gate_scale"]
    eff_s = float(np.clip(st * cfg["strength_mult"], 0.0, 1.0))
    dilate_r = max(1, int(round(1.0 * rate)))
    lag = max(1, min(n - 1, int(round(rate))))
    dt_30 = float(lag) / max(1e-6, rate)

    # Coherent probe + physical time stride keeps fixation damping high at 60/120 fps while tracking saccades
    q_probe = ensure_continuity(q_normalize(gaussian_smooth_1d(q, 0.48 * rate)))
    rel_coh = q_mul(q_conj(q_probe[:-lag]), q_probe[lag:])
    step_coh = np.rad2deg(np.linalg.norm(q_to_rotvec(rel_coh), axis=-1)) / max(1e-6, dt_30)
    vel_deg = np.zeros(n, dtype=np.float64)
    vel_deg[: n - lag] = np.maximum(vel_deg[: n - lag], step_coh)
    vel_deg[lag:] = np.maximum(vel_deg[lag:], step_coh)

    cuts = _detect_quat_cuts(q, rate, 5.0)
    low_deg = 0.90 * g_scale
    high_deg = 2.40 * g_scale
    gate = np.clip(max_dilate_1d(smoothstep((vel_deg - low_deg) / max(1e-6, high_deg - low_deg)), dilate_r), 0.0, 1.0)
    q_filt = ensure_continuity(q_normalize(_smooth_segment_aware(q, 2.0 * s_scale * rate, cuts)))
    q_blend = q_slerp(q_filt, q, gate)
    q_out = q_slerp(q, q_blend, eff_s) if eff_s < 1.0 else q_blend
    return ensure_continuity(q_normalize(q_out))


def stabilize_head_rotations(
    R_seq: np.ndarray,
    *,
    fps: float = 30.0,
    preset: str = "ADAPTIVE",
    strength: float = 1.0,
    valid: np.ndarray | None = None,
) -> np.ndarray:
    """Activity-gated zero-phase head rotation stabilizer on ``(T, 3, 3)`` rotation matrices."""
    R = np.asarray(R_seq, dtype=np.float64)
    if R.ndim != 3 or R.shape[1:] != (3, 3) or R.shape[0] < 3:
        return R.copy()
    eff_preset, cfg = _resolve_preset(preset)
    if eff_preset == "NONE" or cfg is None or float(strength) <= 1e-6:
        return R.copy()
    q = np.stack([q_from_matrix(R[t]) for t in range(R.shape[0])], axis=0)
    q_clean = stabilize_head_quaternions(q, fps=fps, preset=eff_preset, strength=strength, valid=valid)
    return np.stack([q_to_matrix(q_clean[t]) for t in range(R.shape[0])], axis=0)


# ---------------------------------------------------------------------------
# External Google GNM fitter parameter .npz loader (safe, zero pickle)
# ---------------------------------------------------------------------------

def _rodrigues_gnm(rvec: np.ndarray) -> np.ndarray:
    theta = float(np.linalg.norm(rvec))
    if theta < 1e-10:
        rx, ry, rz = float(rvec[0]), float(rvec[1]), float(rvec[2])
        return np.array(((1.0, -rz, ry), (rz, 1.0, -rx), (-ry, rx, 1.0)), dtype=np.float64)
    k = rvec / theta
    K = np.array(((0.0, -k[2], k[1]), (k[2], 0.0, -k[0]), (-k[1], k[0], 0.0)), dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def _decode_str_item(val: Any) -> str:
    if isinstance(val, (bytes, bytearray, np.bytes_)):
        return bytes(val).decode("utf-8", errors="replace").strip()
    return str(val).strip()


def load_external_gnm_params_npz(
    filepath: str | Path,
    *,
    max_frames: int | None = None,
) -> dict[str, Any]:
    """Safely load an external Google GNM OpenXR parameter ``.npz`` sequence (``allow_pickle=False``).

    Enforces zip uncompressed-size, frame-count, and work budgets before array materialization.
    Accepts ``expression`` of shape ``(T, 68)`` (or squeezed ``(1, T, 68)``), optional
    ``expression_names``, optional ``rotations`` ``(T, 4, 3)`` (neck, head, left_eye, right_eye in
    GNM Y-up +Z-fwd axis-angle radians), and optional ``fps`` scalar.
    """
    p = Path(filepath)
    if p.is_symlink() or not p.is_file():
        raise ValueError(f"GNM parameter archive not found: {p}")
    sz = p.stat().st_size
    if sz <= 0 or sz > _MAX_EXTERNAL_NPZ_BYTES:
        raise ValueError(f"GNM parameter archive size out of bounds ({sz} bytes)")

    # Anti-zip-bomb preflight before np.load materializes arrays
    try:
        with zipfile.ZipFile(str(p), "r") as zf:
            total_uncomp = sum(int(info.file_size) for info in zf.infolist())
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise ValueError(f"Corrupt or unreadable GNM .npz archive: {exc}") from exc
    if total_uncomp <= 0 or total_uncomp > _MAX_EXTERNAL_NPZ_UNCOMPRESSED_BYTES:
        raise ValueError(f"GNM parameter archive uncompressed size out of bounds ({total_uncomp} bytes)")

    warnings: list[str] = []
    cap_frames = _MAX_EXTERNAL_NPZ_FRAMES if max_frames is None else max(2, min(int(max_frames), _MAX_EXTERNAL_NPZ_FRAMES))

    try:
        npz_ctx = np.load(str(p), allow_pickle=False)
    except (zipfile.BadZipFile, OSError, EOFError, ValueError) as exc:
        raise ValueError(f"Failed to open GNM .npz archive: {exc}") from exc

    with npz_ctx as d:
        keys = set(d.files)
        expr_key = next((k for k in ("expression", "oxr68", "openxr68", "expressions") if k in keys), None)
        if expr_key is None:
            raise ValueError("Archive missing 'expression' (or 'oxr68') array; expected Google GNM parameter .npz.")
        raw_expr = d[expr_key]
        if getattr(raw_expr, "dtype", None) is None or raw_expr.dtype.kind not in ("f", "i", "u"):
            raise ValueError(f"Expected numeric expression array, got dtype {getattr(raw_expr, 'dtype', None)}")
        while raw_expr.ndim > 2 and raw_expr.shape[0] == 1:
            raw_expr = raw_expr[0]
        if raw_expr.ndim != 2 or raw_expr.shape[0] < 2:
            raise ValueError(f"Expected 2D expression sequence (T, C) with T >= 2, got shape {raw_expr.shape}")
        if int(raw_expr.shape[0]) > _MAX_EXTERNAL_NPZ_FRAMES:
            raise ValueError(f"GNM archive frame count {raw_expr.shape[0]} exceeds limit {_MAX_EXTERNAL_NPZ_FRAMES}")
        if int(raw_expr.shape[0]) * int(raw_expr.shape[1]) > _MAX_EXTERNAL_NPZ_WORK:
            raise ValueError(f"GNM archive work size {raw_expr.shape} exceeds safety limit")

        n_full = int(raw_expr.shape[0])
        if n_full > cap_frames:
            warnings.append(f"Trimmed GNM .npz from {n_full} to {cap_frames} frames")
            raw_expr = raw_expr[:cap_frames]
        expr = np.asarray(raw_expr, dtype=np.float64)
        if not np.isfinite(expr).all():
            warnings.append("Replaced non-finite expression values with clamped defaults")
            expr = np.nan_to_num(expr, nan=0.0, posinf=1.0, neginf=0.0)

        n_f, n_c = int(expr.shape[0]), int(expr.shape[1])
        oxr68 = np.zeros((n_f, 68), dtype=np.float32)

        if "expression_names" in keys:
            raw_names = [_decode_str_item(nm) for nm in np.asarray(d["expression_names"]).ravel().tolist()]
            if len(raw_names) != n_c:
                raise ValueError(
                    f"'expression_names' length ({len(raw_names)}) does not match expression columns ({n_c})."
                )
            matched = 0
            seen_canon: set[str] = set()
            for j, rnm in enumerate(raw_names):
                canon = _SNAKE_TO_OPENXR.get(rnm.lower()) or normalize_openxr_name(rnm)
                if canon and canon in _OXR_INDEX:
                    if canon in seen_canon:
                        raise ValueError(f"Duplicate canonical expression channel {canon!r} in 'expression_names'.")
                    seen_canon.add(canon)
                    oxr68[:, _OXR_INDEX[canon]] = np.clip(expr[:, j], 0.0, 1.0).astype(np.float32)
                    matched += 1
            if matched == 0:
                raise ValueError("None of 'expression_names' matched OpenXR-68 channel names.")
        elif n_c == 68:
            oxr68 = np.clip(expr, 0.0, 1.0).astype(np.float32)
            warnings.append("Assumed OpenXR-68 column order ('expression_names' absent)")
        else:
            raise ValueError(
                f"Expected 68 OpenXR expression channels (or named 'expression_names'), got {n_c}. "
                "Map 383-dim GNM Head expressions with Google's gnm-expression-mapper-v4 first."
            )

        fps = 30.0
        if "fps" in keys:
            try:
                fv = float(np.asarray(d["fps"], dtype=np.float64).reshape(-1)[0])
                if math.isfinite(fv) and 1.0 <= fv <= 240.0:
                    fps = fv
                else:
                    warnings.append(f"Ignored out-of-range fps metadata ({fv!r}); using 30.0")
            except (TypeError, ValueError, IndexError):
                warnings.append("Ignored invalid fps metadata; using 30.0")

        gaze = None
        head_rot_bl = None
        if "rotations" in keys:
            raw_rot = d["rotations"]
            if getattr(raw_rot, "dtype", None) is None or raw_rot.dtype.kind not in ("f", "i", "u"):
                raise ValueError(f"Expected numeric 'rotations' array, got dtype {getattr(raw_rot, 'dtype', None)}")
            while raw_rot.ndim > 3 and raw_rot.shape[0] == 1:
                raw_rot = raw_rot[0]
            if raw_rot.ndim != 3 or raw_rot.shape[0] < n_f or raw_rot.shape[2] != 3:
                raise ValueError(
                    f"Expected 'rotations' of shape (T>={n_f}, J, 3), got {raw_rot.shape}"
                )
            rot = np.asarray(raw_rot[:n_f], dtype=np.float64)
            n_joints = int(rot.shape[1])
            if not np.isfinite(rot).all():
                warnings.append("Replaced non-finite rotation values with 0.0")
                rot = np.nan_to_num(rot, nan=0.0, posinf=0.0, neginf=0.0)

            j_map: dict[str, int] = {}
            if "joints" in keys:
                jnames = [_decode_str_item(jn).lower() for jn in np.asarray(d["joints"]).ravel().tolist()]
                if len(jnames) != n_joints:
                    raise ValueError(
                        f"'joints' length ({len(jnames)}) does not match rotations axis-1 ({n_joints})."
                    )
                for jn in ("neck", "head", "left_eye", "right_eye"):
                    if jn in jnames:
                        j_map[jn] = jnames.index(jn)
            elif n_joints >= 4:
                j_map = {"neck": 0, "head": 1, "left_eye": 2, "right_eye": 3}
            else:
                raise ValueError(f"Expected >= 4 joints in 'rotations' (or explicit 'joints' names), got {n_joints}.")

            if "left_eye" in j_map and "right_eye" in j_map:
                li, ri = j_map["left_eye"], j_map["right_eye"]
                gaze = np.zeros((n_f, 2, 2), dtype=np.float32)
                for fi in range(n_f):
                    for ei, ji in ((0, li), (1, ri)):
                        Re = _rodrigues_gnm(rot[fi, ji])
                        fwd = Re @ np.array((0.0, 0.0, 1.0), dtype=np.float64)
                        yaw = math.atan2(float(fwd[0]), max(1e-6, float(fwd[2])))
                        pitch = math.asin(float(np.clip(fwd[1], -1.0, 1.0)))
                        gaze[fi, ei, 0] = float(np.clip(yaw, -0.65, 0.65))
                        gaze[fi, ei, 1] = float(np.clip(pitch, -0.55, 0.55))

            if "head" in j_map:
                hi = j_map["head"]
                A_gnm_to_bl = np.array(((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)), dtype=np.float64)
                head_rot_bl = np.empty((n_f, 3, 3), dtype=np.float64)
                for fi in range(n_f):
                    Rh = _rodrigues_gnm(rot[fi, hi])
                    head_rot_bl[fi] = A_gnm_to_bl @ Rh @ A_gnm_to_bl.T

    return {
        "oxr68": oxr68,
        "gaze": gaze,
        "head_rot_bl": head_rot_bl,
        "fps": float(fps),
        "frames": int(n_f),
        "source_schema": "GNM_OPENXR_PARAMS_NPZ",
        "warnings": warnings,
    }
