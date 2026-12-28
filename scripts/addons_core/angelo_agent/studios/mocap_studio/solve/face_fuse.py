# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Audio + visual convex mouth fusion & safe video/audio decoding (pure NumPy + Audaspace/WAV).

Guarantees:
- Mouth channels ONLY are blended via convex combination ``w = c * visual + (1 - c) * audio``
  where ``c in [0, 1]`` is per-frame visual lip confidence -> ``w <= max(visual, audio)`` always,
  so the jaw can never double-open.
- Audio bilabial closures (M/B/P) lower jaw ONLY when ``c < 0.6``.
- Non-mouth channels (brows, eyes, cheeks, nose, and all 5 tongue channels) come strictly from video.
- Decodes WAV via stdlib ``wave`` and MP4/MOV/MKV/WEBM/MP3/OGG/FLAC via Blender's ``aud`` module
  with a strict decompression-bomb duration cap.
"""

from __future__ import annotations

from pathlib import Path
import wave

import numpy as np

from ...gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS

MAX_AUDIO_DURATION_S = 600.0
MAX_MEDIA_FILE_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB cap for video files carrying audio tracks

_OXR_INDEX = {name: i for i, name in enumerate(OPENXR_68_EXPRESSIONS)}

# Strictly mouth-only OpenXR channels eligible for audio fusion (never tongue, eyes, brows, nose, cheeks!)
AUDIO_MOUTH_CHANNELS = (
    "JawDrop",
    "LipsToward",
    "LipFunnelerLB",
    "LipFunnelerLT",
    "LipFunnelerRB",
    "LipFunnelerRT",
    "LipPuckerL",
    "LipPuckerR",
    "LipCornerPullerL",
    "LipCornerPullerR",
    "LipStretcherL",
    "LipStretcherR",
)
AUDIO_MOUTH_INDICES = tuple(_OXR_INDEX[nm] for nm in AUDIO_MOUTH_CHANNELS)


def decode_media_audio_mono(filepath: str | Path, *, max_duration_s: float = MAX_AUDIO_DURATION_S) -> tuple[int, np.ndarray, str] | None:
    """Decode audio track from WAV or video container (MP4/MOV/MKV/WEBM/MP3/OGG/FLAC) into mono float32.

    Returns ``(sample_rate, mono_float32, backend)`` or ``None`` if the file has no audio track or
    cannot be decoded in the current environment.
    """
    p = Path(filepath)
    if p.is_symlink() or not p.is_file():
        return None
    if p.stat().st_size <= 12 or p.stat().st_size > MAX_MEDIA_FILE_BYTES:
        return None

    # Fast stdlib PCM WAV path (works headless outside Blender too)
    try:
        with p.open("rb") as fh:
            head = fh.read(12)
        if len(head) == 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            with wave.open(str(p), "rb") as wf:
                nch = int(wf.getnchannels())
                sw = int(wf.getsampwidth())
                sr = int(wf.getframerate())
                nframes = int(wf.getnframes())
                if sr > 0 and nch > 0 and nframes > 0:
                    cap_frames = min(nframes, int(round(max_duration_s * sr)))
                    raw = wf.readframes(cap_frames)
                    if sw == 1:
                        s = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
                    elif sw == 2:
                        s = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                    elif sw == 3:
                        raw_u8 = np.frombuffer(raw, dtype=np.uint8)
                        n_s = len(raw_u8) // 3
                        if n_s > 0:
                            tri = raw_u8[: n_s * 3].reshape((n_s, 3)).astype(np.int32)
                            v24 = tri[:, 0] | (tri[:, 1] << 8) | (tri[:, 2] << 16)
                            v24 = np.where(v24 >= 0x800000, v24 - 0x1000000, v24)
                            s = v24.astype(np.float32) / 8388608.0
                        else:
                            s = None
                    elif sw == 4:
                        s = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
                    else:
                        s = None
                    if s is not None and len(s):
                        if nch > 1:
                            s = s[: (len(s) // nch) * nch].reshape((-1, nch)).mean(axis=1)
                        return sr, np.ascontiguousarray(s, dtype=np.float32), "WAV_STDLIB"
    except Exception:
        pass

    # Blender's built-in Audaspace+FFmpeg decoder handles MP4, MOV, MKV, WEBM, MP3, OGG, FLAC, M4A
    try:
        import aud
    except ImportError:
        return None
    try:
        snd = aud.Sound(str(p))
        mono_snd = snd.rechannel(1)
        if hasattr(mono_snd, "limit"):
            mono_snd = mono_snd.limit(0.0, float(max_duration_s))
        target_sr = 16000
        if hasattr(mono_snd, "resample"):
            mono_snd = mono_snd.resample(target_sr, False)
            sr = target_sr
        else:
            specs = getattr(snd, "specs", None)
            sr = int(specs[0]) if specs and len(specs) >= 1 and specs[0] > 0 else 44100
        data = np.asarray(mono_snd.data(), dtype=np.float32)
        if data.ndim == 2:
            data = data[:, 0]
        if len(data) == 0:
            return None
        return sr, np.ascontiguousarray(data, dtype=np.float32), "AUD_FFMPEG"
    except Exception:
        return None


def extract_audio_mouth_openxr(
    samples: np.ndarray,
    sample_rate: int,
    *,
    fps: float,
    n_frames: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract frame-aligned audio-driven OpenXR mouth weights ``[T, 68]`` and bilabial closure ``[T]``."""
    out = np.zeros((n_frames, 68), dtype=np.float32)
    closure = np.zeros(n_frames, dtype=np.float32)
    s = np.asarray(samples, dtype=np.float32)
    if len(s) < 64 or sample_rate <= 0 or n_frames <= 0:
        return out, closure

    # Normalize amplitude against robust 95th-percentile speech level (never amplifies pure silence)
    rms_all = float(np.sqrt(np.mean(s * s)))
    if rms_all < 1e-4:
        return out, closure

    hop = max(1, int(round(float(sample_rate) / max(1.0, float(fps)))))
    win = max(256, min(4096, hop * 2))
    hann = np.hanning(win).astype(np.float32)
    freqs = np.fft.rfftfreq(win, d=1.0 / float(sample_rate))
    m_low = (freqs >= 120.0) & (freqs < 750.0)
    m_mid = (freqs >= 750.0) & (freqs < 2400.0)
    m_high = (freqs >= 2400.0) & (freqs < 6500.0)

    rms_arr = np.zeros(n_frames, dtype=np.float32)
    low_r = np.zeros(n_frames, dtype=np.float32)
    mid_r = np.zeros(n_frames, dtype=np.float32)
    high_r = np.zeros(n_frames, dtype=np.float32)

    for fi in range(n_frames):
        center = int(round((fi + 0.5) * float(sample_rate) / max(1.0, float(fps))))
        a = max(0, center - win // 2)
        b = min(len(s), a + win)
        seg = np.zeros(win, dtype=np.float32)
        if b > a:
            seg[: b - a] = s[a:b]
        rms_arr[fi] = float(np.sqrt(np.mean(seg * seg)))
        spec = np.abs(np.fft.rfft(seg * hann))
        tot = float(spec.sum()) + 1e-8
        low_r[fi] = float(spec[m_low].sum()) / tot
        mid_r[fi] = float(spec[m_mid].sum()) / tot
        high_r[fi] = float(spec[m_high].sum()) / tot

    ref_rms = max(0.015, float(np.percentile(rms_arr, 95)))
    env = np.clip((rms_arr - 0.08 * ref_rms) / max(1e-5, 0.92 * ref_rms), 0.0, 1.0)
    # 3-frame temporal smoothing for clean speech motion
    if n_frames >= 3:
        env = np.convolve(np.pad(env, 1, mode="edge"), np.array((0.25, 0.5, 0.25), dtype=np.float32), mode="valid")

    # Speech-activity gate: continuous background music/drones have sustained energy with flat modulation
    # and high sub-bass or broadband noise; human speech has syllabic amplitude modulation (2-8 Hz) & mid-band focus.
    if n_frames >= 8:
        speech_band = low_r + mid_r
        # Local modulation contrast over a ~0.5 s window distinguishes syllables from constant music/hum
        mod_w = max(3, min(15, int(round(0.4 * float(fps)))))
        pad_l = mod_w // 2
        pad_r = mod_w - 1 - pad_l
        ep = np.pad(env, (pad_l, pad_r), mode="edge")
        local_mean = np.convolve(ep, np.ones(mod_w, dtype=np.float32) / float(mod_w), mode="valid")
        local_std = np.sqrt(np.maximum(0.0, np.convolve((ep - np.mean(env)) ** 2, np.ones(mod_w, dtype=np.float32) / float(mod_w), mode="valid")))
        local_dev = np.abs(env - local_mean)
        # Gate down frames that look like constant background music (low modulation & sustained plateau)
        syllabic_gate = np.clip((np.maximum(local_dev, 0.6 * local_std) - 0.03) / 0.10, 0.0, 1.0)
        band_gate = np.clip((speech_band - 0.45) / 0.25, 0.0, 1.0)
        env = env * np.clip(0.15 + 0.85 * syllabic_gate, 0.0, 1.0) * band_gate

    # Map speech envelope + spectral bands to mouth OpenXR channels (bounded in [0, 1])
    jaw = np.clip(env * (0.45 + 0.55 * mid_r * 2.0), 0.0, 0.85)
    round_w = np.clip(env * np.clip((low_r - 0.25) * 2.2, 0.0, 1.0), 0.0, 0.80)
    wide_w = np.clip(env * np.clip((high_r - 0.12) * 2.5, 0.0, 1.0), 0.0, 0.70)

    # Bilabial closure heuristic: sudden dip in envelope right before/between vocal bursts
    if n_frames >= 5:
        local_peak = np.maximum.reduce([
            np.roll(env, -2), np.roll(env, -1), np.roll(env, 1), np.roll(env, 2),
        ])
        local_peak[:2] = env[:2]
        local_peak[-2:] = env[-2:]
        closure = np.clip((local_peak - env) * 2.0 * (env < 0.18).astype(np.float32), 0.0, 1.0)

    out[:, _OXR_INDEX["JawDrop"]] = jaw
    out[:, _OXR_INDEX["LipsToward"]] = np.clip(closure * 0.85, 0.0, 1.0)
    for nm in ("LipFunnelerLB", "LipFunnelerLT", "LipFunnelerRB", "LipFunnelerRT"):
        out[:, _OXR_INDEX[nm]] = round_w * 0.75
    for nm in ("LipPuckerL", "LipPuckerR"):
        out[:, _OXR_INDEX[nm]] = round_w * 0.65
    for nm in ("LipCornerPullerL", "LipCornerPullerR", "LipStretcherL", "LipStretcherR"):
        out[:, _OXR_INDEX[nm]] = wide_w * 0.55
    return out, closure


def fuse_visual_and_audio_face(
    visual_oxr: np.ndarray,
    visual_lip_conf: np.ndarray,
    audio_oxr: np.ndarray,
    audio_closure: np.ndarray | None = None,
    *,
    allow_unseen_face_audio: bool = False,
) -> np.ndarray:
    """Convex mouth fusion: ``w = c * visual + (1 - c) * audio`` on mouth channels ONLY.

    Invariants:
    - For every mouth channel ``k`` and frame ``t``: ``out[t, k] <= max(visual[t, k], audio[t, k])``
      (convex combination cannot exceed the larger input -> jaw never double-opens!).
    - When the face is completely unseen (``c <= 1e-4`` and ``allow_unseen_face_audio=False``),
      audio does NOT invent mouth motion (prevents background music from opening a closed/unseen mouth).
    - When visual confidence is strong (``c >= 0.6``) and the mouth is visually closed (``JawDrop < 0.05``),
      audio cannot pry the closed mouth open (suppresses background music bleed on silent dancers).
    - Audio lip closures may lower ``JawDrop`` ONLY when ``c < 0.6``.
    - All non-mouth channels (brows, eyes, cheeks, nose, and all 5 tongue channels) are copied
      strictly unchanged from ``visual_oxr``.
    """
    vis = np.clip(np.nan_to_num(np.asarray(visual_oxr, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    aud_w = np.clip(np.nan_to_num(np.asarray(audio_oxr, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    c = np.clip(np.nan_to_num(np.asarray(visual_lip_conf, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    if vis.shape != aud_w.shape or vis.ndim != 2 or vis.shape[1] != 68:
        raise ValueError("visual_oxr and audio_oxr must both have shape (T, 68)")
    if c.ndim != 1 or len(c) != len(vis):
        raise ValueError("visual_lip_conf must have shape (T,)")

    out = vis.copy()
    jaw_i = _OXR_INDEX["JawDrop"]
    # Effective visual trust weight c_eff in [0, 1]:
    # 1. If face was never seen on a frame (c == 0) and audio-only isn't explicitly enabled -> keep visual (0)
    # 2. If visual strongly observes a closed mouth (c >= 0.6 and JawDrop < 0.05) -> trust visual closure (c_eff = 1)
    c_eff = c.copy()
    if not allow_unseen_face_audio:
        c_eff = np.where(c <= 1e-4, 1.0, c_eff)
    vis_closed = (c >= 0.6) & (vis[:, jaw_i] < 0.05)
    c_eff = np.where(vis_closed, 1.0, c_eff)

    c_col = c_eff[:, None]
    idx = np.array(AUDIO_MOUTH_INDICES, dtype=np.int32)
    out[:, idx] = c_col * vis[:, idx] + (1.0 - c_col) * aud_w[:, idx]

    if audio_closure is not None and len(audio_closure) == len(vis):
        cl = np.clip(np.nan_to_num(np.asarray(audio_closure, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
        low_c = (c < 0.6) & (c > 1e-4 if not allow_unseen_face_audio else True)
        if np.any(low_c):
            # Attenuate jaw only when visual lip confidence is < 0.6 (keeps convex upper bound intact!)
            damp = np.where(low_c, 1.0 - 0.70 * cl * (1.0 - c / 0.6), 1.0)
            out[:, jaw_i] = np.clip(out[:, jaw_i] * damp, 0.0, 1.0)

    return out
