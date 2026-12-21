# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FFmpeg binary discovery, cached hardware encoder detection, and codec flag builders (v3.2.0)."""

from __future__ import annotations

import os
from pathlib import Path
import platform
import shutil
import subprocess
import threading

from . import child_process

_LOCK = threading.Lock()
_BINARY_CACHE = {}  # (name, path_env) -> resolved binary path
_ENCODERS_LIST_CACHE = {}  # ffmpeg_bin -> frozenset[str]
_ENCODER_CACHE = {}  # (ffmpeg_bin, codec_key, use_hw) -> (encoder_name, is_hw)
_AUDIO_ENCODER_CACHE = {}  # ffmpeg_bin -> encoder_name
_FAILED_HW_ENCODERS = set()  # (ffmpeg_bin, encoder_name)

_HW_CANDIDATES = {
    "h264": {
        "darwin": ("h264_videotoolbox",),
        "windows": ("h264_nvenc", "h264_qsv", "h264_amf"),
        "linux": ("h264_nvenc", "h264_qsv", "h264_amf"),
    },
    "hevc": {
        "darwin": ("hevc_videotoolbox",),
        "windows": ("hevc_nvenc", "hevc_qsv", "hevc_amf"),
        "linux": ("hevc_nvenc", "hevc_qsv", "hevc_amf"),
    },
    "prores": {
        "darwin": ("prores_videotoolbox",),
        "windows": (),
        "linux": (),
    },
}

_SW_FALLBACK = {
    "h264": "libx264",
    "hevc": "libx265",
    "prores": "prores_ks",
}


class ConformFfmpegError(RuntimeError):
    """Raised when an FFmpeg/FFprobe subprocess fails."""


def normalize_codec(codec):
    key = str(codec or "h264").strip().lower()
    if key in {"h265", "x265", "hevc", "hevc_videotoolbox", "hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"}:
        return "hevc"
    if key in {"x264", "h264", "avc", "avc1", "h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf", "libx264"}:
        return "h264"
    if key in {"prores", "prores_ks", "prores_videotoolbox"}:
        return "prores"
    return key


def _fallback_binary_paths(name):
    if os.name == "nt":
        exe = name if name.lower().endswith(".exe") else f"{name}.exe"
        roots = [
            Path("C:/ffmpeg/bin"),
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ffmpeg" / "bin",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links",
            Path.home() / "scoop" / "shims",
            Path("C:/ProgramData/chocolatey/bin"),
        ]
        return [r / exe for r in roots if str(r)]
    return [Path(prefix) / name for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")]


def find_ffmpeg_binary(name="ffmpeg"):
    """Locate ``ffmpeg`` or ``ffprobe`` via env override, PATH, or common install roots."""
    env_key = "ANGELO_FFMPEG_BIN" if name == "ffmpeg" else "ANGELO_FFPROBE_BIN"
    override = os.environ.get(env_key, "").strip()
    if override and Path(override).is_file():
        return str(Path(override).resolve())
    cache_key = (str(name), os.environ.get("PATH", ""))
    with _LOCK:
        cached = _BINARY_CACHE.get(cache_key)
    if cached and Path(cached).is_file():
        return cached
    found = shutil.which(name) or (shutil.which(f"{name}.exe") if os.name == "nt" else None)
    if not found:
        for cand in _fallback_binary_paths(name):
            if cand.is_file():
                found = str(cand)
                break
    resolved = str(Path(found).resolve()) if found else ""
    if resolved:
        with _LOCK:
            _BINARY_CACHE[cache_key] = resolved
    return resolved


def hw_encoding_enabled():
    raw = os.environ.get("ANGELO_FFMPEG_HW", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def list_encoders(ffmpeg_bin):
    """Return cached frozenset of encoder names compiled into ``ffmpeg_bin``."""
    ff_key = str(ffmpeg_bin or "")
    if not ff_key:
        return frozenset()
    with _LOCK:
        cached = _ENCODERS_LIST_CACHE.get(ff_key)
    if cached is not None:
        return cached
    try:
        proc = child_process.run(
            [ff_key, "-hide_banner", "-encoders"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    if proc.returncode != 0:
        return frozenset()
    names = set()
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in {"V", "A", "S"}:
            names.add(parts[1])
    frozen = frozenset(names)
    if frozen:
        with _LOCK:
            _ENCODERS_LIST_CACHE[ff_key] = frozen
    return frozen


def mark_hw_encoder_failed(ffmpeg_bin, encoder_name):
    """Remember a runtime HW encoder failure so subsequent encodes skip it immediately."""
    ff_key = str(ffmpeg_bin or "")
    enc = str(encoder_name or "")
    with _LOCK:
        _FAILED_HW_ENCODERS.add((ff_key, enc))
        for k, val in list(_ENCODER_CACHE.items()):
            if k[0] == ff_key and val[0] == enc:
                _ENCODER_CACHE.pop(k, None)


def candidate_video_encoders(ffmpeg_bin, codec="h264", *, allow_hw=None):
    """Return ordered list of ``(encoder_name, is_hw)`` attempts (all HW candidates then SW fallback)."""
    ff_key = str(ffmpeg_bin or "")
    codec_key = normalize_codec(codec)
    use_hw = hw_encoding_enabled() if allow_hw is None else bool(allow_hw)
    available = list_encoders(ff_key)
    with _LOCK:
        failed = {enc for fbin, enc in _FAILED_HW_ENCODERS if fbin == ff_key}
    attempts = []
    if use_hw:
        sys_key = platform.system().lower()
        for cand in _HW_CANDIDATES.get(codec_key, {}).get(sys_key, ()):
            if cand in available and cand not in failed:
                attempts.append((cand, True))
    sw = _SW_FALLBACK.get(codec_key, "libx264")
    if sw in available or not available:
        if all(enc != sw for enc, _hw in attempts):
            attempts.append((sw, False))
    elif "libx264" in available and all(enc != "libx264" for enc, _hw in attempts):
        attempts.append(("libx264", False))
    return attempts or [(sw, False)]


def detect_video_encoder(ffmpeg_bin, codec="h264", *, allow_hw=None):
    """Return preferred ``(encoder_name, is_hw)`` with cached hardware encoder probe."""
    codec_key = normalize_codec(codec)
    use_hw = hw_encoding_enabled() if allow_hw is None else bool(allow_hw)
    cache_key = (str(ffmpeg_bin), codec_key, use_hw)
    with _LOCK:
        cached = _ENCODER_CACHE.get(cache_key)
    if cached is not None:
        return cached
    chosen = candidate_video_encoders(ffmpeg_bin, codec=codec_key, allow_hw=use_hw)[0]
    with _LOCK:
        _ENCODER_CACHE[cache_key] = chosen
    return chosen


def detect_audio_encoder(ffmpeg_bin):
    """Prefer native Apple AudioToolbox AAC on macOS when compiled in, else built-in ``aac``."""
    ff_key = str(ffmpeg_bin or "")
    with _LOCK:
        cached = _AUDIO_ENCODER_CACHE.get(ff_key)
    if cached is not None:
        return cached
    available = list_encoders(ff_key)
    chosen = "aac_at" if (platform.system().lower() == "darwin" and "aac_at" in available) else "aac"
    if available:
        with _LOCK:
            _AUDIO_ENCODER_CACHE[ff_key] = chosen
    return chosen


def video_encoder_args(encoder, *, crf=18, fps=24, bitrate_kbps=0, preset="fast"):
    """Build codec-specific quality & GOP flags so segments concatenate cleanly with ``-c:v copy``."""
    gop = max(1, int(round(float(fps))))
    pix_fmt = "yuv422p10le" if encoder.startswith("prores") else "yuv420p"
    args = ["-c:v", encoder, "-g", str(gop), "-pix_fmt", pix_fmt]
    if encoder.endswith("_videotoolbox"):
        if encoder == "prores_videotoolbox":
            args.extend(["-profile:v", "3", "-allow_sw", "1"])
        else:
            q = max(35, min(92, int(round(95 - float(crf) * 1.4))))
            if bitrate_kbps and int(bitrate_kbps) > 0:
                args.extend(["-b:v", f"{int(bitrate_kbps)}k"])
            else:
                args.extend(["-q:v", str(q)])
            args.extend(["-allow_sw", "1"])
            if encoder.startswith("hevc_"):
                args.extend(["-tag:v", "hvc1"])
    elif encoder.endswith("_nvenc"):
        args.extend(["-preset", "p4", "-rc", "vbr", "-cq", str(int(crf)), "-b:v", "0"])
        if encoder.startswith("hevc_"):
            args.extend(["-tag:v", "hvc1"])
    elif encoder.endswith("_qsv"):
        args.extend(["-global_quality", str(int(crf))])
        if encoder.startswith("hevc_"):
            args.extend(["-tag:v", "hvc1"])
    elif encoder.endswith("_amf"):
        qp = max(1, min(51, int(crf)))
        args.extend(["-rc", "cqp", "-qp_i", str(qp), "-qp_p", str(qp), "-qp_b", str(qp)])
        if encoder.startswith("hevc_"):
            args.extend(["-tag:v", "hvc1"])
    elif encoder == "prores_ks":
        args.extend(["-profile:v", "3"])
    else:
        args.extend(["-preset", str(preset), "-crf", str(int(crf)), "-threads", "0"])
        if encoder == "libx265":
            args.extend(["-tag:v", "hvc1"])
    return args
