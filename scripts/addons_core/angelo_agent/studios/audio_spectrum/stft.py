# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy dual-window STFT multi-band EQ, spectral-flux onset/BPM detector & attack/release envelope (zero bpy)."""

from __future__ import annotations

import math
import numpy as np


def compute_log_band_edges(n_bands, f_min=20.0, f_max=16000.0):
    """Return ``n_bands + 1`` logarithmically spaced frequency edges (Hz)."""
    nb = max(2, min(32, int(n_bands)))
    lo = max(10.0, float(f_min))
    hi = max(lo * 2.0, float(f_max))
    return [round(float(v), 2) for v in np.geomspace(lo, hi, nb + 1)]


def apply_attack_release(values_1d, fps, *, attack_ms=15.0, release_ms=120.0):
    """Causal exponential attack/release envelope follower using exact ``1 - exp(-dt / tau)``."""
    x = np.asarray(values_1d, dtype=np.float64)
    if len(x) == 0:
        return x.astype(np.float32)
    dt = 1.0 / max(1.0, float(fps))
    tau_a = max(1e-4, float(attack_ms) * 1e-3)
    tau_r = max(1e-4, float(release_ms) * 1e-3)
    ca = 1.0 - math.exp(-dt / tau_a)
    cr = 1.0 - math.exp(-dt / tau_r)
    out = np.empty_like(x)
    y = float(x[0])
    out[0] = y
    for i in range(1, len(x)):
        v = float(x[i])
        y = y + (ca if v > y else cr) * (v - y)
        out[i] = y
    return out.astype(np.float32)


MAX_FRAMES = 7200  # 5 minutes @ 24 fps hard cap to prevent unbounded STFT allocation


def _fractional_band_energy(one_sided_power, freqs, f_lo, f_hi):
    """Parseval-consistent fractional-bin integrated RMS band amplitude (zero level jump across window sizes)."""
    if len(freqs) < 2:
        return 0.0
    df = float(freqs[1] - freqs[0])
    if df <= 0.0:
        return 0.0
    bin_lo = max(0.0, float(f_lo) / df)
    bin_hi = min(float(len(freqs) - 1), float(f_hi) / df)
    if bin_hi <= bin_lo:
        idx = int(round(bin_lo))
        return math.sqrt(max(0.0, float(one_sided_power[min(idx, len(one_sided_power) - 1)])))
    i0 = int(math.floor(bin_lo))
    i1 = min(int(math.ceil(bin_hi)), len(one_sided_power) - 1)
    total = 0.0
    for bi in range(i0, i1 + 1):
        b_start = max(bin_lo, bi - 0.5)
        b_end = min(bin_hi, bi + 0.5)
        wt = max(0.0, b_end - b_start)
        if wt > 0.0:
            total += wt * float(one_sided_power[bi])
    return math.sqrt(max(0.0, total))


def detect_onsets_and_bpm(mono, sr, *, hop=512, win=2048, sensitivity=1.4, min_gap_ms=120.0):
    """Fixed 512-hop log-magnitude spectral flux onset detector + autocorrelation BPM & confidence."""
    x = np.asarray(mono, dtype=np.float32)
    n = len(x)
    if n < win:
        return {"onset_times_s": [], "bpm": 0.0, "bpm_confidence": 0.0, "flux_hop_s": hop / max(1.0, float(sr))}
    n_hops = 1 + (n - win) // hop
    hann = np.hanning(win).astype(np.float32)
    flux = np.zeros(n_hops, dtype=np.float64)
    prev_log = None
    for i in range(n_hops):
        seg = x[i * hop: i * hop + win] * hann
        log_mag = np.log1p(10.0 * np.abs(np.fft.rfft(seg)))
        if prev_log is not None:
            diff = log_mag - prev_log
            flux[i] = float(np.sum(diff[diff > 0.0]))
        prev_log = log_mag

    # Rolling-median adaptive threshold
    half_med = 8
    thr = np.zeros_like(flux)
    for i in range(n_hops):
        seg_f = flux[max(0, i - half_med): min(n_hops, i + half_med + 1)]
        med = float(np.median(seg_f))
        mad = float(np.median(np.abs(seg_f - med))) + 1e-6
        thr[i] = med + float(sensitivity) * max(mad * 1.4826, med * 0.25 + 1e-4)

    hop_s = float(hop) / float(sr)
    min_gap_hops = max(1, int(round((float(min_gap_ms) * 1e-3) / hop_s)))
    onset_hops = []
    last_h = -min_gap_hops - 1
    for i in range(1, n_hops - 1):
        if flux[i] > thr[i] and flux[i] >= flux[i - 1] and flux[i] > flux[i + 1]:
            if i - last_h >= min_gap_hops:
                onset_hops.append(i)
                last_h = i

    half_win_s = 0.5 * float(win) / float(sr)
    onset_times = [round(float(h_i) * hop_s + half_win_s, 4) for h_i in onset_hops]

    # O(n log n) FFT autocorrelation BPM estimator over 60..200 BPM
    bpm, conf = 0.0, 0.0
    if n_hops > 16 and float(np.std(flux)) > 1e-6:
        f_zm = flux - np.mean(flux)
        n_fft = 1 << int(math.ceil(math.log2(max(2, 2 * n_hops - 1))))
        F = np.fft.rfft(f_zm, n=n_fft)
        ac = np.fft.irfft(F * np.conj(F), n=n_fft)[:n_hops]
        ac0 = float(ac[0])
        if ac0 > 1e-9:
            ac /= ac0
            lag_min = max(1, int(round((60.0 / 200.0) / hop_s)))
            lag_max = min(len(ac) - 1, int(round((60.0 / 60.0) / hop_s)))
            if lag_max > lag_min:
                sub = ac[lag_min: lag_max + 1]
                best_k = int(np.argmax(sub))
                best_lag = lag_min + best_k
                bpm = round(60.0 / (float(best_lag) * hop_s), 2)
                conf = round(max(0.0, min(1.0, float(sub[best_k]))), 4)

    return {"onset_times_s": onset_times, "bpm": bpm, "bpm_confidence": conf, "flux_hop_s": hop_s}


def analyze_audio_spectrum(
    mono,
    sr,
    *,
    fps=24.0,
    fps_base=1.0,
    frame_start=1,
    frame_end=None,
    bands=8,
    f_min=20.0,
    f_max=16000.0,
    attack_ms=15.0,
    release_ms=120.0,
    onset_sensitivity=1.4,
    min_onset_gap_ms=120.0,
    normalize_mode="PER_BAND",
):
    """Full dual-window STFT (8192 low / 2048 mid-high) + onset/BPM + attack/release envelope analysis."""
    x = np.asarray(mono, dtype=np.float32)
    sr_f = max(1.0, float(sr))
    dur_s = float(len(x)) / sr_f
    eff_fps = max(1.0, float(fps) / max(1e-6, float(fps_base)))
    f0 = int(frame_start)
    if frame_end is None:
        f1 = f0 + max(1, int(math.ceil(dur_s * eff_fps))) - 1
    else:
        f1 = max(f0, int(frame_end))
    n_frames = f1 - f0 + 1
    if n_frames > MAX_FRAMES:
        raise ValueError(f"Frame range {f0}..{f1} ({n_frames} frames) exceeds safety cap MAX_FRAMES={MAX_FRAMES}")

    edges = compute_log_band_edges(bands, f_min=f_min, f_max=min(float(f_max), 0.49 * sr_f))
    nb = len(edges) - 1
    raw_bands = np.zeros((n_frames, nb), dtype=np.float32)

    win_lo = 8192
    win_hi = 2048
    hann_lo = np.hanning(win_lo).astype(np.float32)
    hann_hi = np.hanning(win_hi).astype(np.float32)
    # Parseval one-sided power normalization: sum(p_one_sided) == mean(x_windowed^2) independent of window size!
    norm_lo = max(1e-6, float(np.sum(hann_lo * hann_lo)) * win_lo)
    norm_hi = max(1e-6, float(np.sum(hann_hi * hann_hi)) * win_hi)
    freqs_lo = np.fft.rfftfreq(win_lo, d=1.0 / sr_f)
    freqs_hi = np.fft.rfftfreq(win_hi, d=1.0 / sr_f)
    scale_lo = np.ones(len(freqs_lo), dtype=np.float64)
    scale_lo[1:-1] = 2.0
    scale_hi = np.ones(len(freqs_hi), dtype=np.float64)
    scale_hi[1:-1] = 2.0

    def _window_at(center_idx, win_len):
        half = win_len // 2
        s0 = center_idx - half
        s1 = s0 + win_len
        if s0 >= 0 and s1 <= len(x):
            return x[s0:s1]
        buf = np.zeros(win_len, dtype=np.float32)
        src0, src1 = max(0, s0), min(len(x), s1)
        if src1 > src0:
            dst0 = src0 - s0
            buf[dst0: dst0 + (src1 - src0)] = x[src0:src1]
        return buf

    for fi in range(n_frames):
        # Exact non-drifting sample center: round((frame - start) * fps_base / fps * rate)
        center = int(round(float(fi) * float(fps_base) / max(1e-6, float(fps)) * sr_f))
        seg_lo = _window_at(center, win_lo) * hann_lo
        seg_hi = _window_at(center, win_hi) * hann_hi
        p_lo = ((np.abs(np.fft.rfft(seg_lo)) ** 2) * scale_lo) / norm_lo
        p_hi = ((np.abs(np.fft.rfft(seg_hi)) ** 2) * scale_hi) / norm_hi
        for bi in range(nb):
            fl, fh = edges[bi], edges[bi + 1]
            if fh <= 350.0:
                val = _fractional_band_energy(p_lo, freqs_lo, fl, fh)
            else:
                val = _fractional_band_energy(p_hi, freqs_hi, fl, fh)
            raw_bands[fi, bi] = float(val)

    # Per-band peak normalization (default) prevents pink-noise bass from crushing high treble bands,
    # with a noise floor at 5% of global peak so silent bands don't amplify numerical noise to 1.0!
    g_peak = max(1e-6, float(np.max(raw_bands)))
    if str(normalize_mode or "PER_BAND").upper() == "GLOBAL":
        norm_bands = np.clip(raw_bands / g_peak, 0.0, 1.0)
    else:
        band_peaks_raw = np.maximum(np.max(raw_bands, axis=0), g_peak * 0.05)
        norm_bands = np.clip(raw_bands / band_peaks_raw[None, :], 0.0, 1.0)
    smoothed = np.zeros_like(norm_bands)
    for bi in range(nb):
        smoothed[:, bi] = apply_attack_release(norm_bands[:, bi], eff_fps, attack_ms=attack_ms, release_ms=release_ms)

    onset_res = detect_onsets_and_bpm(x, sr_f, sensitivity=onset_sensitivity, min_gap_ms=min_onset_gap_ms)
    onset_frames = sorted({
        f0 + int(round(t_s * eff_fps))
        for t_s in onset_res["onset_times_s"]
        if f0 <= f0 + int(round(t_s * eff_fps)) <= f1
    })
    onset_pulse = np.zeros(n_frames, dtype=np.float32)
    for ofr in onset_frames:
        onset_pulse[ofr - f0] = 1.0
    onset_env = apply_attack_release(onset_pulse, eff_fps, attack_ms=5.0, release_ms=release_ms)

    # 64-bin compact waveform preview for UI card display
    n_bins = 64
    wf_preview = []
    if len(x) >= n_bins:
        chunks = np.array_split(np.abs(x), n_bins)
        wf_preview = [round(float(np.max(c)), 4) for c in chunks]
    else:
        wf_preview = [round(float(v), 4) for v in np.abs(x)]

    return {
        "duration_s": round(dur_s, 4),
        "sample_rate": int(sr),
        "fps": round(eff_fps, 4),
        "frame_start": f0,
        "frame_end": f1,
        "frame_count": n_frames,
        "band_count": nb,
        "band_edges_hz": edges,
        "band_peaks": [round(float(np.max(smoothed[:, bi])), 4) for bi in range(nb)],
        "raw_band_peaks": [round(float(np.max(raw_bands[:, bi])), 6) for bi in range(nb)],
        "normalize_mode": "GLOBAL" if str(normalize_mode or "PER_BAND").upper() == "GLOBAL" else "PER_BAND",
        "bpm": onset_res["bpm"],
        "bpm_confidence": onset_res["bpm_confidence"],
        "onsets": onset_frames,
        "onset_count": len(onset_frames),
        "waveform_preview": wf_preview,
        "bands_matrix": smoothed,       # (n_frames, nb) float32
        "onset_envelope": onset_env,    # (n_frames,) float32
    }


def band_index_for_frequency(freq_hz, band_edges_hz):
    """Map legacy single ``audio_freq_hz`` into its containing multi-band STFT bin index."""
    f = float(freq_hz)
    n = max(1, len(band_edges_hz) - 1)
    for i in range(n):
        if band_edges_hz[i] <= f <= band_edges_hz[i + 1]:
            return i
    return 0 if f < band_edges_hz[0] else (n - 1)
