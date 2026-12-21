# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hardware-accelerated FFmpeg wrapper for zero-Blender incremental NLE conform & fast stitching (v3.2.0).

Auto-detects platform hardware encoders (Apple Silicon VideoToolbox, NVIDIA NVENC, Intel QSV,
AMD AMF) with safe automatic CPU fallback (``libx264``/``libx265``), zero-reencode GOP
stream-copy concat/mux, and ITU-R BS.1770-4 loudness mastering. Stdlib-only at import.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import child_process, shared_replace
from .video_conform_encoders import (  # noqa: F401
    ConformFfmpegError,
    _ENCODER_CACHE,
    _HW_CANDIDATES,
    _SW_FALLBACK,
    candidate_video_encoders,
    detect_audio_encoder,
    detect_video_encoder,
    find_ffmpeg_binary,
    hw_encoding_enabled,
    list_encoders,
    mark_hw_encoder_failed,
    normalize_codec,
    video_encoder_args,
)


def _safe_media_path(path):
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Media path must be a non-empty string")
    if any(ch in raw for ch in ("\x00", "\n", "\r")):
        raise ValueError("Media path contains forbidden control characters")
    resolved = Path(raw).resolve()
    res_s = str(resolved)
    if any(ch in res_s for ch in ("\x00", "\n", "\r")):
        raise ValueError("Resolved media path contains forbidden control characters")
    return resolved


def _concat_escape(path):
    return str(_safe_media_path(path)).replace("\\", "/").replace("'", "'\\''")


def _check_finite(val, name, *, lo=None, hi=None, strict_pos=False):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{name} must be finite")
    if strict_pos and f <= 0.0:
        raise ValueError(f"{name} must be positive")
    if lo is not None and f < lo:
        raise ValueError(f"{name} must be >= {lo}")
    if hi is not None and f > hi:
        raise ValueError(f"{name} must be <= {hi}")
    return f


def _validate_video_params(width, height, fps, codec="h264", dest_path=None):
    if isinstance(width, bool) or isinstance(height, bool):
        raise ValueError("width and height must be integers")
    w = int(width)
    h = int(height)
    if w <= 0 or h <= 0 or w > 16384 or h > 16384:
        raise ValueError(f"Invalid video dimensions: {w}x{h}")
    if (w % 2) != 0 or (h % 2) != 0:
        raise ValueError(f"Video dimensions must be even for yuv420p/yuv422p10le: {w}x{h}")
    fps_f = _check_finite(fps, "fps", lo=0.01, hi=240.0, strict_pos=True)
    codec_key = normalize_codec(codec)
    if codec_key == "prores" and dest_path is not None and Path(dest_path).suffix.lower() == ".mp4":
        raise ValueError("ProRes codec requires a .mov container, not .mp4")
    return w, h, fps_f, codec_key


def _validate_trim(in_s, out_s):
    in_f = _check_finite(in_s, "in_s", lo=0.0) if in_s is not None else None
    out_f = _check_finite(out_s, "out_s", strict_pos=True) if out_s is not None else None
    if in_f is not None and out_f is not None and out_f <= in_f:
        raise ValueError(f"Trim out_s ({out_f}) must be greater than in_s ({in_f})")
    return in_f, out_f


def _run_ffmpeg(cmd, *, timeout=300.0):
    try:
        proc = child_process.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise ConformFfmpegError(f"FFmpeg execution failed: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        tail = "\n".join(err.splitlines()[-12:]) if err else f"exit code {proc.returncode}"
        raise ConformFfmpegError(f"FFmpeg command failed ({proc.returncode}): {tail}")
    return proc


def _atomic_tmp(dest_path, suffix=None):
    dest = _safe_media_path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    ext = suffix if suffix is not None else (dest.suffix or ".mp4")
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_ff_", suffix=ext, dir=str(dest.parent))
    os.close(fd)
    return dest, Path(tmp_name)


def _copy_to_tmp(src_path, tmp_out):
    with shared_replace.open_file(src_path, nofollow=True) as sfh, open(tmp_out, "wb") as dfh:
        shutil.copyfileobj(sfh, dfh, 1024 * 1024)


def _run_with_encoder_fallback(ff, codec_key, allow_hw, build_cmd):
    attempts = candidate_video_encoders(ff, codec=codec_key, allow_hw=allow_hw)
    last_exc = None
    for cand_enc, cand_hw in attempts:
        try:
            _run_ffmpeg(build_cmd(cand_enc))
            return cand_enc, cand_hw
        except ConformFfmpegError as exc:
            last_exc = exc
            if cand_hw:
                mark_hw_encoder_failed(ff, cand_enc)
    raise last_exc or ConformFfmpegError("No video encoder succeeded")


def encode_image_sequence(
    frame_paths,
    dest_mp4,
    *,
    width,
    height,
    fps=24,
    codec="h264",
    crf=18,
    allow_hw=None,
    ffmpeg_bin=None,
):
    """Encode an ordered list of image frames into a video without launching Blender."""
    frames = [_safe_media_path(p) for p in (frame_paths or ())]
    if not frames:
        raise ConformFfmpegError("Cannot encode empty frame list")
    w, h, fps_f, codec_key = _validate_video_params(width, height, fps, codec=codec, dest_path=dest_mp4)
    ff = ffmpeg_bin or find_ffmpeg_binary("ffmpeg")
    if not ff:
        raise ConformFfmpegError("ffmpeg binary not found")
    dur = 1.0 / fps_f
    dest, tmp_out = _atomic_tmp(dest_mp4)
    list_path = None
    try:
        fd, list_name = tempfile.mkstemp(prefix=".angelo_list_", suffix=".txt", dir=str(dest.parent))
        list_path = Path(list_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for fp in frames:
                fh.write(f"file '{_concat_escape(fp)}'\n")
                fh.write(f"duration {dur:.8f}\n")
            fh.write(f"file '{_concat_escape(frames[-1])}'\n")
        vf = (
            f"scale={w}:{h}:flags=bicubic:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
        used_enc, used_hw = _run_with_encoder_fallback(
            ff, codec_key, allow_hw,
            lambda enc: [
                ff, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-protocol_whitelist", "file",
                "-f", "concat", "-safe", "0", "-i", str(list_path),
                "-r", str(fps_f), "-vf", vf, "-an",
                *video_encoder_args(enc, crf=crf, fps=fps_f),
                "-movflags", "+faststart",
                str(tmp_out),
            ],
        )
        shared_replace.replace(tmp_out, dest)
        return {"path": str(dest), "encoder": used_enc, "hw_accelerated": used_hw, "frames": len(frames)}
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise
    finally:
        if list_path is not None:
            list_path.unlink(missing_ok=True)


def normalize_video_clip(
    src_path,
    dest_mp4,
    *,
    width,
    height,
    fps=24,
    in_s=None,
    out_s=None,
    codec="h264",
    crf=18,
    allow_hw=None,
    ffmpeg_bin=None,
):
    """Trim and normalize one source video clip into a conform-ready video-only segment."""
    src = _safe_media_path(src_path)
    w, h, fps_f, codec_key = _validate_video_params(width, height, fps, codec=codec, dest_path=dest_mp4)
    in_f, out_f = _validate_trim(in_s, out_s)
    ff = ffmpeg_bin or find_ffmpeg_binary("ffmpeg")
    if not ff:
        raise ConformFfmpegError("ffmpeg binary not found")
    dest, tmp_out = _atomic_tmp(dest_mp4)
    vf = (
        f"fps={fps_f},"
        f"scale={w}:{h}:flags=bicubic:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )

    def _cmd(enc):
        cmd = [ff, "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file"]
        if in_f is not None and in_f > 0.0:
            cmd.extend(["-ss", f"{in_f:.6f}"])
        cmd.extend(["-i", str(src)])
        if out_f is not None:
            dur = out_f - (in_f or 0.0)
            cmd.extend(["-t", f"{dur:.6f}"])
        cmd.extend([
            "-vf", vf, "-an",
            *video_encoder_args(enc, crf=crf, fps=fps_f),
            "-movflags", "+faststart",
            str(tmp_out),
        ])
        return cmd

    try:
        used_enc, used_hw = _run_with_encoder_fallback(ff, codec_key, allow_hw, _cmd)
        shared_replace.replace(tmp_out, dest)
        return {"path": str(dest), "encoder": used_enc, "hw_accelerated": used_hw}
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise


def concat_video_segments_copy(segment_paths, dest_mp4, *, ffmpeg_bin=None):
    """Concatenate normalized video segments with ZERO video re-encoding (``-c:v copy``)."""
    segs = [_safe_media_path(p) for p in (segment_paths or ())]
    if not segs:
        raise ConformFfmpegError("Cannot concatenate empty segment list")
    dest, tmp_out = _atomic_tmp(dest_mp4)
    if len(segs) == 1:
        try:
            _copy_to_tmp(segs[0], tmp_out)
            shared_replace.replace(tmp_out, dest)
            return str(dest)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
    ff = ffmpeg_bin or find_ffmpeg_binary("ffmpeg")
    if not ff:
        raise ConformFfmpegError("ffmpeg binary not found")
    list_path = None
    try:
        fd, list_name = tempfile.mkstemp(prefix=".angelo_cat_", suffix=".txt", dir=str(dest.parent))
        list_path = Path(list_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for sp in segs:
                fh.write(f"file '{_concat_escape(sp)}'\n")
        cmd = [
            ff, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file",
            "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-c:v", "copy", "-an", "-movflags", "+faststart",
            str(tmp_out),
        ]
        _run_ffmpeg(cmd)
        shared_replace.replace(tmp_out, dest)
        return str(dest)
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise
    finally:
        if list_path is not None:
            list_path.unlink(missing_ok=True)


def mix_and_master_audio(
    audio_tracks,
    dest_m4a,
    *,
    target_lufs=-14.0,
    true_peak_db=-1.0,
    lra=11.0,
    sample_rate=48000,
    bitrate_kbps=192,
    ffmpeg_bin=None,
):
    """Mix audio tracks with delay/gain and BS.1770-4 loudness mastering."""
    tracks = list(audio_tracks or ())
    if not tracks:
        return ""
    sr = int(_check_finite(sample_rate, "sample_rate", lo=8000, hi=192000))
    br = int(_check_finite(bitrate_kbps, "bitrate_kbps", lo=32, hi=512))
    lufs_c = max(-70.0, min(-5.0, _check_finite(target_lufs, "target_lufs")))
    tp_c = max(-9.0, min(0.0, _check_finite(true_peak_db, "true_peak_db")))
    lra_c = max(1.0, min(50.0, _check_finite(lra, "lra")))
    ff = ffmpeg_bin or find_ffmpeg_binary("ffmpeg")
    if not ff:
        raise ConformFfmpegError("ffmpeg binary not found")
    dest, tmp_out = _atomic_tmp(dest_m4a, suffix=".m4a")
    acodec = detect_audio_encoder(ff)

    input_args = []
    base_filters = []
    labels = []
    for idx, tr in enumerate(tracks):
        src = _safe_media_path(tr["source"])
        in_f, out_f = _validate_trim(tr.get("in_s"), tr.get("out_s"))
        gain_db = _check_finite(tr.get("gain_db", 0.0), "gain_db", lo=-120.0, hi=60.0)
        start_s = _check_finite(tr.get("start_s", 0.0), "start_s", lo=0.0)
        input_args.extend(["-protocol_whitelist", "file", "-i", str(src)])
        chain = [f"aresample={sr}"]
        if in_f is not None or out_f is not None:
            parts = []
            if in_f is not None:
                parts.append(f"start={in_f:.6f}")
            if out_f is not None:
                parts.append(f"end={out_f:.6f}")
            chain.append("atrim=" + ":".join(parts))
            chain.append("asetpts=PTS-STARTPTS")
        if abs(gain_db) > 1e-4:
            chain.append(f"volume={gain_db:.2f}dB")
        start_ms = int(round(start_s * 1000.0))
        if start_ms > 0:
            chain.append(f"adelay={start_ms}:all=1")
        lbl = f"a{idx}"
        base_filters.append(f"[{idx}:a]" + ",".join(chain) + f"[{lbl}]")
        labels.append(f"[{lbl}]")

    if len(labels) == 1:
        mixed_lbl = labels[0]
    else:
        base_filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0[amixed]")
        mixed_lbl = "[amixed]"

    def _build_cmd(master_filter):
        parts = list(base_filters) + [f"{mixed_lbl}{master_filter}[aout]"]
        return [
            ff, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
            *input_args,
            "-filter_complex", ";".join(parts),
            "-map", "[aout]",
            "-c:a", acodec, "-b:a", f"{br}k", "-ar", str(sr),
            str(tmp_out),
        ]

    loudnorm = f"loudnorm=I={lufs_c:.1f}:TP={tp_c:.1f}:LRA={lra_c:.1f}:linear=true,aresample={sr}"
    fallback = f"alimiter=limit=-1dB,aresample={sr}"
    try:
        try:
            _run_ffmpeg(_build_cmd(loudnorm))
        except ConformFfmpegError:
            _run_ffmpeg(_build_cmd(fallback))
        shared_replace.replace(tmp_out, dest)
        return str(dest)
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise


def mux_video_and_audio_copy(video_path, audio_path, dest_mp4, *, shortest=False, ffmpeg_bin=None):
    """Mux pre-encoded video and audio streams with ZERO re-encoding (``-c:v copy -c:a copy``)."""
    vid = _safe_media_path(video_path)
    dest, tmp_out = _atomic_tmp(dest_mp4)
    if not audio_path:
        try:
            _copy_to_tmp(vid, tmp_out)
            shared_replace.replace(tmp_out, dest)
            return str(dest)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
    aud = _safe_media_path(audio_path)
    ff = ffmpeg_bin or find_ffmpeg_binary("ffmpeg")
    if not ff:
        raise ConformFfmpegError("ffmpeg binary not found")
    cmd = [
        ff, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-protocol_whitelist", "file", "-i", str(vid),
        "-protocol_whitelist", "file", "-i", str(aud),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy", "-c:a", "copy",
    ]
    if shortest:
        cmd.append("-shortest")
    cmd.extend(["-movflags", "+faststart", str(tmp_out)])
    try:
        _run_ffmpeg(cmd)
        shared_replace.replace(tmp_out, dest)
        return str(dest)
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise


def _parse_rate(raw):
    text = str(raw or "").strip()
    if not text or text == "0/0":
        return 0.0
    if "/" in text:
        num, den = text.split("/", 1)
        try:
            n_f, d_f = float(num), float(den)
            return round(n_f / d_f, 4) if d_f > 0.0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(text), 4)
    except ValueError:
        return 0.0


def probe_media(path, *, ffprobe_bin=None):
    """Return compact stream/format metadata via ``ffprobe`` (or empty dict if unavailable)."""
    fp = ffprobe_bin or find_ffmpeg_binary("ffprobe")
    if not fp:
        return {}
    try:
        resolved = _safe_media_path(path)
    except ValueError:
        return {}
    if not resolved.is_file():
        return {}
    try:
        proc = child_process.run(
            [
                fp, "-v", "error", "-protocol_whitelist", "file",
                "-print_format", "json", "-show_format", "-show_streams", str(resolved),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    try:
        data = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except ValueError:
        return {}
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fps = _parse_rate((vstream or {}).get("avg_frame_rate")) or _parse_rate((vstream or {}).get("r_frame_rate"))
    nb_raw = str((vstream or {}).get("nb_frames", ""))
    sr_raw = str((astream or {}).get("sample_rate", ""))
    return {
        "duration_s": float(fmt.get("duration") or 0.0),
        "size_bytes": int(fmt.get("size") or 0),
        "video_codec": (vstream or {}).get("codec_name", ""),
        "pix_fmt": (vstream or {}).get("pix_fmt", ""),
        "fps": fps,
        "width": int((vstream or {}).get("width") or 0),
        "height": int((vstream or {}).get("height") or 0),
        "nb_frames": int(nb_raw) if nb_raw.isdigit() else 0,
        "audio_codec": (astream or {}).get("codec_name", ""),
        "sample_rate": int(sr_raw) if sr_raw.isdigit() else 0,
    }
