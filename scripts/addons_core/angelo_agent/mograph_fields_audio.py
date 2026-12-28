# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""WAV/Sequencer audio envelope evaluation and stateful DELAY field integrators for MoGraph Fields."""

import math
import wave

import bpy
import numpy as np

from .v300_path_guard import require_read_path

_AUDIO_WAV_CACHE = {}  # {resolved_path_str: (mtime_ns, size, sample_rate, mono_float32)}
_MAX_AUDIO_WAV_BYTES = 64 * 1024 * 1024
_DELAY_STATE = {}      # {(scene_uid, field_name, target_name): {"last_frame": int, "value": ndarray, "velocity": ndarray}}
_MAX_DELAY_ENTRIES = 128
_AUDIO_BAND_RANGES = {
    "LOW": (20.0, 250.0),
    "BASS": (20.0, 250.0),
    "MID": (250.0, 2000.0),
    "HIGH": (2000.0, 16000.0),
    "TREBLE": (2000.0, 16000.0),
}


def _field_scene_uid(scene):
    if scene is None:
        return "none"
    uid = getattr(scene, "session_uid", None)
    if isinstance(uid, int) and not isinstance(uid, bool):
        return uid
    name = getattr(scene, "name", None)
    return f"name:{name}" if isinstance(name, str) and name else f"id:{id(scene)}"


def reset_delay_state(scene=None):
    """Clear stateful DELAY field integrators (for a specific scene or globally)."""
    if scene is None:
        _DELAY_STATE.clear()
        return
    suid = _field_scene_uid(scene)
    for k in [k for k in _DELAY_STATE if k[0] == suid]:
        _DELAY_STATE.pop(k, None)


def _on_fields_load_post(_dummy=None):
    _DELAY_STATE.clear()
    _AUDIO_WAV_CACHE.clear()


_persistent = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", None)
if callable(_persistent):
    _on_fields_load_post = _persistent(_on_fields_load_post)


def _ensure_fields_load_handler():
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    load_post = getattr(handlers, "load_post", None)
    if load_post is not None and hasattr(load_post, "append"):
        try:
            if _on_fields_load_post not in load_post:
                load_post.append(_on_fields_load_post)
        except Exception:
            pass


_ensure_fields_load_handler()


def _scene_fps(scene):
    render = getattr(scene, "render", None) if scene is not None else None
    fps = float(getattr(render, "fps", 24.0) or 24.0)
    fps_base = float(getattr(render, "fps_base", 1.0) or 1.0)
    return max(1.0, fps / max(1e-6, fps_base))


def _load_wav_samples(raw_path, read_path_fn=None):
    """Load mono float32 PCM samples in [-1, 1] and sample rate from a WAV file (cached by mtime/size)."""
    if not raw_path:
        return None
    text = str(raw_path)
    if hasattr(bpy, "path") and hasattr(bpy.path, "abspath"):
        text = bpy.path.abspath(text)
    reader = read_path_fn if read_path_fn is not None else require_read_path
    resolved = reader(text)
    if resolved.is_symlink() or not resolved.is_file():
        return None
    st = resolved.stat()
    key = str(resolved)
    cached = _AUDIO_WAV_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2], cached[3]
    try:
        with wave.open(key, "rb") as wf:
            nch = int(wf.getnchannels())
            sw = int(wf.getsampwidth())
            sr = int(wf.getframerate())
            nframes = int(wf.getnframes())
            raw = wf.readframes(nframes)
        if sr <= 0 or nch <= 0 or not raw:
            return None
        if sw == 1:
            samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif sw == 2:
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        elif sw == 3:
            b = np.frombuffer(raw, dtype=np.uint8).reshape((-1, 3))
            vals = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
            vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
            samples = vals.astype(np.float32) / 8388608.0
        elif sw == 4:
            samples = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
        else:
            return None
        if nch > 1:
            samples = samples[: (len(samples) // nch) * nch].reshape((-1, nch)).mean(axis=1)
        mono = np.ascontiguousarray(samples, dtype=np.float32)
    except Exception:
        # Fallback to Wave 2 in-process aud decoder so MP3/OGG/FLAC/float WAV work identically in MoGraph Audio Fields!
        try:
            from .studios.audio_spectrum.decode import decode_audio_mono
            sr, mono, _backend = decode_audio_mono(resolved)
        except Exception:
            return None
    cur_bytes = sum(v[3].nbytes for v in _AUDIO_WAV_CACHE.values())
    while _AUDIO_WAV_CACHE and (len(_AUDIO_WAV_CACHE) >= 16 or cur_bytes + mono.nbytes > _MAX_AUDIO_WAV_BYTES):
        old_k = next(iter(_AUDIO_WAV_CACHE))
        cur_bytes -= _AUDIO_WAV_CACHE.pop(old_k)[3].nbytes
    _AUDIO_WAV_CACHE[key] = (st.st_mtime_ns, st.st_size, sr, mono)
    return sr, mono


def _compute_audio_energy(mono, sr, t_sec, fps, field):
    """Compute real RMS or FFT frequency-band energy over the frame window around ``t_sec``."""
    win_ms = field.get("audio_window_ms")
    base_win = max(64, int(round(sr * (float(win_ms) * 1e-3 if win_ms is not None else (1.0 / fps)))))
    # Narrow low-frequency sub-bass bands need >= 2048 samples so frequency resolution covers <= 40 Hz cleanly
    need_fft_res = field.get("audio_freq_min_hz") is not None or field.get("audio_freq_max_hz") is not None or field.get("audio_band")
    win_len = max(base_win, 2048 if need_fft_res else 64)
    center = int(round(max(0.0, float(t_sec)) * sr))
    start = max(0, center - win_len // 2)
    end = min(len(mono), start + win_len)
    if end <= start:
        return 0.0, 0.0
    seg = mono[start:end]
    rms = float(np.sqrt(np.mean(seg * seg)))

    band_name = str(field.get("audio_band") or "").upper()
    f_lo = field.get("audio_freq_min_hz")
    f_hi = field.get("audio_freq_max_hz")
    if band_name in _AUDIO_BAND_RANGES and f_lo is None and f_hi is None:
        f_lo, f_hi = _AUDIO_BAND_RANGES[band_name]
    elif field.get("audio_bandwidth_hz") is not None and field.get("audio_freq_hz") is not None:
        fc = float(field["audio_freq_hz"])
        bw = max(1.0, float(field["audio_bandwidth_hz"]))
        f_lo, f_hi = max(0.0, fc - 0.5 * bw), fc + 0.5 * bw

    if f_lo is not None or f_hi is not None:
        lo_hz = float(f_lo) if f_lo is not None else 0.0
        hi_hz = float(f_hi) if f_hi is not None else (0.5 * sr)
        n_seg = len(seg)
        hann = np.hanning(n_seg).astype(np.float32)
        spec = np.fft.rfft(seg * hann)
        freqs = np.fft.rfftfreq(n_seg, d=1.0 / float(sr))
        mask = (freqs >= lo_hz) & (freqs <= hi_hz)
        if np.any(mask):
            power = np.abs(spec) ** 2
            scale_bin = np.ones_like(power)
            if len(scale_bin) > 2:
                scale_bin[1:-1] = 2.0
            win_pow = max(1e-6, float(np.sum(hann * hann)))
            band_ms = float(np.sum(power[mask] * scale_bin[mask])) / (float(n_seg) * win_pow)
            band_rms = math.sqrt(max(0.0, band_ms))
        else:
            band_rms = 0.0
        return rms, float(band_rms * math.sqrt(2.0))

    return rms, float(rms * math.sqrt(2.0))


def _eval_audio_field(pts_n3, field, frame, scene, ctr, r_in, r_out, read_path_fn=None):
    """Evaluate real WAV or Sequence Editor sound-strip envelope at ``frame / fps`` with explicit source metadata."""
    n = pts_n3.shape[0]
    fps = _scene_fps(scene)
    frame_start = int(getattr(scene, "frame_start", 1)) if scene is not None else 1
    amp = max(0.0, float(field.get("audio_amp", 1.0)))

    wav_path = field.get("audio_path")
    source_kind = "NONE"
    strip_name = None
    t_sec = max(0.0, (int(frame) - frame_start) / fps)
    strip_gain = 1.0

    if wav_path:
        source_kind = "WAV_FILE"
    elif scene is not None:
        seq_ed = getattr(scene, "sequence_editor", None)
        strips = (
            getattr(seq_ed, "strips_all", None)
            or getattr(seq_ed, "sequences_all", None)
            or getattr(seq_ed, "sequences", None)
            or ()
        ) if seq_ed is not None else ()
        for st in strips:
            if getattr(st, "type", "") != "SOUND" or getattr(st, "mute", False):
                continue
            f0 = int(getattr(st, "frame_final_start", getattr(st, "frame_start", 1)))
            f1 = int(getattr(st, "frame_final_end", f0 + 100000))
            if f0 <= int(frame) < f1:
                snd = getattr(st, "sound", None)
                fp = getattr(snd, "filepath", "") if snd is not None else ""
                if fp:
                    wav_path = fp
                    source_kind = "SEQUENCE_STRIP"
                    strip_name = getattr(st, "name", "")
                    raw_start = getattr(st, "frame_start", None)
                    if raw_start is not None:
                        t_sec = max(0.0, (float(frame) - float(raw_start)) / fps)
                    else:
                        s_off = float(getattr(st, "frame_offset_start", getattr(st, "left_handle_offset", 0.0)))
                        t_sec = max(0.0, (float(frame) - float(f0) + s_off) / fps)
                    strip_gain = max(0.0, float(getattr(st, "volume", 1.0)))
                    break

    if wav_path:
        try:
            loaded = _load_wav_samples(wav_path, read_path_fn=read_path_fn)
        except Exception as err:
            meta = {
                "kind": source_kind, "path": str(wav_path), "strip_name": strip_name,
                "warning": f"audio_load_failed:{err}", "rms": 0.0, "energy": 0.0, "time_s": round(t_sec, 4),
            }
            return np.zeros(n, dtype=np.float32), meta
        if loaded is not None:
            sr, mono = loaded
            rms, raw_energy = _compute_audio_energy(mono, sr, t_sec, fps, field)
            energy = float(np.clip(raw_energy * amp * strip_gain, 0.0, 1.0))
            if field.get("spatial_falloff"):
                d = np.linalg.norm(pts_n3 - ctr, axis=1)
                fall = 1.0 - np.clip((d - r_in) / (r_out - r_in), 0.0, 1.0)
                w = (fall * energy).astype(np.float32)
            else:
                w = np.full(n, energy, dtype=np.float32)
            meta = {
                "kind": source_kind, "path": str(wav_path), "strip_name": strip_name,
                "sample_rate": int(sr), "time_s": round(t_sec, 4),
                "rms": round(rms, 6), "energy": round(energy, 6), "warning": None,
            }
            return w, meta
        meta = {
            "kind": source_kind, "path": str(wav_path), "strip_name": strip_name,
            "warning": "audio_file_unreadable_or_not_wav", "rms": 0.0, "energy": 0.0, "time_s": round(t_sec, 4),
        }
        return np.zeros(n, dtype=np.float32), meta

    meta = {
        "kind": "NONE", "path": None, "strip_name": None,
        "warning": "no_audio_source_attached", "rms": 0.0, "energy": 0.0, "time_s": round(t_sec, 4),
    }
    return np.zeros(n, dtype=np.float32), meta


def _step_delay_field(target_w, field, frame, scene, target_name=""):
    """Stateful per-(scene_uid, field_name, target_name) spring/blend/even delay integrator across frames."""
    _ensure_fields_load_handler()
    suid = _field_scene_uid(scene)
    fname = str(field.get("name") or "Delay")
    tname = str(target_name or "")
    key = (suid, fname, tname)
    frame_i = int(frame)
    frame_start = int(getattr(scene, "frame_start", 1)) if scene is not None else 1
    tgt = np.asarray(target_w, dtype=np.float32)

    prev = _DELAY_STATE.get(key)
    if prev is None or frame_i <= frame_start or frame_i < prev["last_frame"] or prev["value"].shape != tgt.shape:
        val = tgt.copy()
        vel = np.zeros_like(tgt)
        _DELAY_STATE[key] = {"last_frame": frame_i, "value": val.copy(), "velocity": vel.copy()}
        return np.clip(val, 0.0, 1.0)

    if frame_i == prev["last_frame"]:
        return np.clip(prev["value"].copy(), 0.0, 1.0)

    steps = min(frame_i - prev["last_frame"], 120)
    val = prev["value"].copy()
    vel = prev["velocity"].copy()
    mode = str(field.get("delay_mode") or "SPRING").upper()
    sp = float(np.clip(float(field.get("delay_spring", 0.4)), 0.01, 0.98))

    if mode == "BLEND":
        for _ in range(steps):
            val = val * sp + tgt * (1.0 - sp)
        vel.fill(0.0)
    elif mode == "EVEN":
        max_step = max(0.01, (1.0 - sp) * 0.5)
        for _ in range(steps):
            val = val + np.clip(tgt - val, -max_step, max_step)
        vel.fill(0.0)
    else:  # SPRING
        k = float(field.get("delay_stiffness", 0.20 + 0.45 * sp))
        damp = float(field.get("delay_damping", 0.55 + 0.35 * sp))
        for _ in range(steps):
            acc = (tgt - val) * k
            vel = (vel + acc) * damp
            val = val + vel

    _DELAY_STATE[key] = {"last_frame": frame_i, "value": val.copy(), "velocity": vel.copy()}
    return np.clip(val, 0.0, 1.0).astype(np.float32)
