# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform safe audio header validation & in-process aud/wave PCM decoding (macOS/Windows/Linux)."""

from __future__ import annotations

from pathlib import Path
import wave

import numpy as np

MAX_AUDIO_FILE_BYTES = 64 * 1024 * 1024  # 64 MB
MAX_AUDIO_DURATION_S = 600.0             # 10 minutes cap (~115 MB mono float32 @ 48 kHz)


def detect_audio_format_magic(path):
    """Validate regular non-symlink audio file & magic bytes (rejects renamed playlists/scripts)."""
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise ValueError(f"Audio path must be a regular non-symlink file: {p}")
    size = p.stat().st_size
    if size <= 12 or size > MAX_AUDIO_FILE_BYTES:
        raise ValueError(f"Audio file size {size} B outside safe bounds (12..{MAX_AUDIO_FILE_BYTES} B)")
    with p.open("rb") as fh:
        head = fh.read(16)
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "WAV"
    if head[:4] == b"fLaC":
        return "FLAC"
    if head[:4] == b"OggS":
        return "OGG"
    if head[:3] == b"ID3":
        return "MP3"
    # Raw MPEG-1/2/2.5 Layer I/II/III frame sync (11 sync bits + valid version != 01 + valid layer != 00; rejects UTF-16 BOM)
    if (
        len(head) >= 4
        and head[0] == 0xFF
        and (head[1] & 0xE0) == 0xE0
        and (head[1] & 0x18) != 0x08
        and (head[1] & 0x06) != 0x00
        and (head[2] & 0xF0) != 0xF0
        and (head[2] & 0x0C) != 0x0C
    ):
        return "MP3"
    raise ValueError(f"Unrecognized or disallowed audio file magic header in '{p.name}' (supported: WAV, MP3, OGG, FLAC)")


def _decode_wav_stdlib(path):
    """Pure Python 3.13 stdlib ``wave`` + NumPy PCM decoder (zero audioop, zero external deps)."""
    with wave.open(str(path), "rb") as wf:
        nch = int(wf.getnchannels())
        sw = int(wf.getsampwidth())
        sr = int(wf.getframerate())
        nframes = int(wf.getnframes())
        if sr <= 0 or nch <= 0 or nframes <= 0:
            raise ValueError("Invalid WAV stream parameters")
        dur_s = float(nframes) / float(sr)
        if dur_s > MAX_AUDIO_DURATION_S:
            raise ValueError(f"Audio duration {dur_s:.1f}s exceeds safety cap ({MAX_AUDIO_DURATION_S:.0f}s)")
        raw = wf.readframes(nframes)
    if sw == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sw == 2:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape((-1, 3))
        vals = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
        samples = vals.astype(np.float32) / 8388608.0
    elif sw == 4:
        samples = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw} bytes")
    if nch > 1:
        samples = samples[: (len(samples) // nch) * nch].reshape((-1, nch)).mean(axis=1)
    return sr, np.ascontiguousarray(samples, dtype=np.float32), "WAV_STDLIB"


def decode_audio_mono(path):
    """Decode WAV/MP3/OGG/FLAC into ``(sample_rate, mono_float32, backend_name)`` safely in-process."""
    fmt = detect_audio_format_magic(path)
    if fmt == "WAV":
        try:
            return _decode_wav_stdlib(path)
        except wave.Error:
            # IEEE_FLOAT (format tag 3) or non-PCM WAV: fall through to Blender's built-in Audaspace+FFmpeg decoder!
            pass

    # Non-WAV compressed formats (MP3/OGG/FLAC) & float WAV: use Blender's built-in Audaspace+FFmpeg in-process!
    try:
        import aud
    except ImportError as err:
        raise RuntimeError(
            f"Format {fmt} requires Angelo's built-in 'aud' module (Audaspace+FFmpeg); use PCM WAV in standalone Python."
        ) from err
    snd = aud.Sound(str(path))
    specs = getattr(snd, "specs", None)
    sr = int(specs[0]) if specs and len(specs) >= 1 and specs[0] > 0 else 44100
    length = getattr(snd, "length", 0)
    if length and float(length) / float(sr) > MAX_AUDIO_DURATION_S:
        raise ValueError(f"Audio duration {float(length) / float(sr):.1f}s exceeds safety cap ({MAX_AUDIO_DURATION_S:.0f}s)")
    # Hard decompression-bomb guard: limit stream BEFORE decoding to RAM so compressed files cannot exhaust memory!
    mono_snd = snd.rechannel(1)
    if hasattr(mono_snd, "limit"):
        mono_snd = mono_snd.limit(0.0, MAX_AUDIO_DURATION_S + 1.0)
    data = np.asarray(mono_snd.data(), dtype=np.float32)
    if data.ndim == 2:
        data = data[:, 0]
    dur_s = float(len(data)) / float(sr)
    if dur_s > MAX_AUDIO_DURATION_S:
        raise ValueError(f"Decoded audio duration {dur_s:.1f}s exceeds safety cap ({MAX_AUDIO_DURATION_S:.0f}s)")
    if len(data) == 0:
        raise ValueError(f"Decoded audio '{Path(path).name}' contains 0 samples")
    return sr, np.ascontiguousarray(data, dtype=np.float32), f"AUD_{fmt}"
