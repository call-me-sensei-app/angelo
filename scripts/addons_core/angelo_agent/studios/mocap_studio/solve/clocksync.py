# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-phone clock synchronization (NTP RTT offset+drift regression + audio chirp sync).

Consumer smartphones have ~20–80 ppm clock drift (50 ppm = 30 ms over 10 min) and variable frame
rates. This module fits ``t_host = t_phone + offset + drift * (t_phone - t_ref)`` from lowest-RTT
ping exchanges, optionally refines with audio clap/chirp FFT cross-correlation (compensating ~2.9 ms/m
acoustic propagation delay), and interpolates variable-rate 2D detections onto a common time grid.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SPEED_OF_SOUND_MPS = 343.0


@dataclass(frozen=True)
class ClockModel:
    """Linear clock mapping from client (phone) seconds to host seconds."""

    offset_s: float       # host - client at t_ref_s
    drift_ppm: float      # parts-per-million clock rate difference
    t_ref_s: float
    median_rtt_ms: float
    samples_used: int

    def to_host_time(self, t_client_s: float | np.ndarray) -> float | np.ndarray:
        dt = t_client_s - self.t_ref_s
        return t_client_s + self.offset_s + (self.drift_ppm * 1e-6) * dt


def fit_ntp_clock_model(
    samples: list[tuple[float, float, float, float]],
    *,
    keep_best_fraction: float = 0.5,
) -> ClockModel:
    """Fit ``ClockModel`` from NTP-style 4-tuples ``(t0, t1, t2, t3)`` in seconds.

    ``t0`` = client send, ``t1`` = host recv, ``t2`` = host send, ``t3`` = client recv.
    Offset ``θ = ((t1 - t0) + (t2 - t3)) / 2``, RTT ``δ = (t3 - t0) - (t2 - t1)``.
    """
    if not samples:
        return ClockModel(offset_s=0.0, drift_ppm=0.0, t_ref_s=0.0, median_rtt_ms=0.0, samples_used=0)
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 4:
        raise ValueError("samples must have shape (N, 4) of (t0, t1, t2, t3)")

    t0, t1, t2, t3 = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
    rtt = np.maximum(0.0, (t3 - t0) - (t2 - t1))
    theta = 0.5 * ((t1 - t0) + (t2 - t3))
    t_mid = 0.5 * (t0 + t3)

    # Keep lowest-RTT subset to reject Wi-Fi congestion spikes
    n_keep = max(1, int(np.ceil(len(arr) * max(0.1, min(1.0, float(keep_best_fraction))))))
    order = np.argsort(rtt)[:n_keep]
    t_sel = t_mid[order]
    th_sel = theta[order]
    rtt_sel = rtt[order]

    t_ref = float(np.mean(t_sel))
    dt = t_sel - t_ref
    denom = float(np.dot(dt, dt))
    if len(t_sel) >= 2 and denom > 1e-6:
        slope = float(np.dot(dt, th_sel - float(np.mean(th_sel))) / denom)
        offset = float(np.mean(th_sel))
        drift_ppm = slope * 1e6
    else:
        offset = float(np.median(th_sel))
        drift_ppm = 0.0

    return ClockModel(
        offset_s=offset,
        drift_ppm=drift_ppm,
        t_ref_s=t_ref,
        median_rtt_ms=round(float(np.median(rtt_sel)) * 1000.0, 3),
        samples_used=int(n_keep),
    )


def audio_clap_offset_seconds(
    ref_audio: np.ndarray,
    other_audio: np.ndarray,
    *,
    sample_rate: int = 16000,
    distance_diff_m: float = 0.0,
) -> tuple[float, float]:
    """Estimate lag ``other_time -> ref_time`` in seconds via FFT cross-correlation of energy envelopes.

    ``distance_diff_m`` = ``dist_other_to_source - dist_ref_to_source`` (positive means ``other`` is
    further away and hears the clap later by ``distance_diff_m / 343`` s).
    Returns ``(offset_seconds, peak_correlation_ratio)``.
    """
    a = np.abs(np.asarray(ref_audio, dtype=np.float64)).ravel()
    b = np.abs(np.asarray(other_audio, dtype=np.float64)).ravel()
    if len(a) < 8 or len(b) < 8:
        return 0.0, 0.0
    a = a - np.mean(a)
    b = b - np.mean(b)
    n_fft = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.fft.rfft(a, n=n_fft) * np.conj(np.fft.rfft(b, n=n_fft)), n=n_fft)
    peak_idx = int(np.argmax(corr))
    lag_samples = peak_idx if peak_idx <= n_fft // 2 else peak_idx - n_fft
    med = float(np.median(np.abs(corr))) + 1e-12
    ratio = float(corr[peak_idx] / med)
    # Compensate acoustic propagation delay (~2.915 ms per metre)
    acoustic_s = float(distance_diff_m) / SPEED_OF_SOUND_MPS
    offset_s = (float(lag_samples) / float(max(1, int(sample_rate)))) + acoustic_s
    return offset_s, round(ratio, 3)


def resample_tracks_to_common_time(
    timestamps_s: np.ndarray,
    points_2d: np.ndarray,
    conf: np.ndarray,
    target_times_s: np.ndarray,
    *,
    max_interp_gap_s: float = 0.15,
) -> tuple[np.ndarray, np.ndarray]:
    """Interpolate variable-FPS 2D detections ``(N, J, 2)`` & ``conf (N, J)`` onto ``target_times_s (T,)``."""
    ts = np.asarray(timestamps_s, dtype=np.float64)
    pts = np.asarray(points_2d, dtype=np.float64)
    cf = np.asarray(conf, dtype=np.float64)
    tgt = np.asarray(target_times_s, dtype=np.float64)
    n_t = len(tgt)
    n_j = pts.shape[1]
    out_pts = np.full((n_t, n_j, 2), np.nan, dtype=np.float64)
    out_cf = np.zeros((n_t, n_j), dtype=np.float64)
    if len(ts) == 0 or n_t == 0:
        return out_pts, out_cf

    order = np.argsort(ts)
    ts = ts[order]
    pts = pts[order]
    cf = cf[order]

    for j in range(n_j):
        ok = (cf[:, j] > 0.05) & np.all(np.isfinite(pts[:, j, :]), axis=-1)
        valid_ts = ts[ok]
        if len(valid_ts) == 0:
            continue
        if len(valid_ts) == 1:
            near = np.abs(tgt - valid_ts[0]) <= max_interp_gap_s
            out_pts[near, j, :] = pts[ok, j, :][0]
            out_cf[near, j] = cf[ok, j][0]
            continue
        vp = pts[ok, j, :]
        vc = cf[ok, j]
        idx = np.searchsorted(valid_ts, tgt)
        for ti, t_val in enumerate(tgt):
            k = int(idx[ti])
            if k <= 0:
                if abs(t_val - valid_ts[0]) <= max_interp_gap_s:
                    out_pts[ti, j] = vp[0]
                    out_cf[ti, j] = vc[0]
            elif k >= len(valid_ts):
                if abs(t_val - valid_ts[-1]) <= max_interp_gap_s:
                    out_pts[ti, j] = vp[-1]
                    out_cf[ti, j] = vc[-1]
            else:
                t_a, t_b = valid_ts[k - 1], valid_ts[k]
                gap = t_b - t_a
                if gap <= 1e-9:
                    if abs(t_val - t_a) <= max_interp_gap_s:
                        pick = k - 1 if vc[k - 1] >= vc[k] else k
                        out_pts[ti, j] = vp[pick]
                        out_cf[ti, j] = vc[pick]
                elif gap <= max_interp_gap_s:
                    u = (t_val - t_a) / gap
                    out_pts[ti, j] = (1.0 - u) * vp[k - 1] + u * vp[k]
                    out_cf[ti, j] = min(vc[k - 1], vc[k])
    return out_pts, out_cf
