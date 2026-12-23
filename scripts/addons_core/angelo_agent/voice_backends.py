# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Voice Capture & Playback backend adapters (v3.3.0).

Supports macOS, Windows, and Linux consistently without macOS-only gates:
- ``ffmpeg``: Native OS audio capture (macOS ``avfoundation``, Windows ``dshow`` with real
  enumerated device resolution, Linux ``pulse`` / ``alsa``).
- ``sounddevice``: Optional PortAudio Python package (native WASAPI on Windows, CoreAudio
  on macOS, PulseAudio/PipeWire/ALSA on Linux; auto-resamples hardware rates to target rate).

Dictation engine discovery & execution live in ``voice_dictation_engines`` and are re-exported
here for backwards compatibility.
"""

from array import array
import importlib.util
import os
import queue
import re
import shutil
import sys
import threading

from . import child_process
from .voice_dictation_engines import (  # noqa: F401
    DICTATION_ENGINE_IDS,
    DICTATION_ENGINES_META,
    find_vosk_model,
    find_whisper_cpp_cli,
    find_whisper_cpp_model,
    probe_dictation_engines,
    run_dictation_with_engine,
    whisper_cpp_command,
)

AUDIO_BACKEND_IDS = ("auto", "ffmpeg", "sounddevice")

AUDIO_BACKENDS_META = {
    "auto": {"label": "Auto (Best available OS audio backend)"},
    "ffmpeg": {"label": "FFmpeg OS Audio (avfoundation / DirectShow / PulseAudio)"},
    "sounddevice": {"label": "PortAudio (sounddevice — native WASAPI / CoreAudio / PipeWire)"},
}


def _norm_platform(platform=None):
    plat = str(sys.platform if platform is None else platform).lower()
    if plat.startswith("linux"):
        return "linux"
    if plat.startswith("win") or plat == "cygwin":
        return "win32"
    return plat


def _has_python_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def audio_executable(name, platform=None, environ=None):
    """Locate ``ffmpeg`` or ``ffplay`` across macOS, Windows, and Linux."""
    plat = _norm_platform(platform)
    path_env = (os.environ if environ is None else environ).get("PATH")
    found = shutil.which(name, path=path_env)
    if found:
        return found
    if plat == "win32" and not name.lower().endswith(".exe"):
        found_exe = shutil.which(name + ".exe", path=path_env)
        if found_exe:
            return found_exe
    if plat == "darwin":
        for prefix in ("/opt/homebrew/bin/", "/usr/local/bin/"):
            cand = prefix + name
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


def default_microphone_device(platform=None):
    plat = _norm_platform(platform)
    return "0" if plat == "darwin" else "default"


def microphone_hint(platform=None):
    """OS-appropriate microphone guidance for the Voice UI."""
    plat = _norm_platform(platform)
    if plat == "darwin":
        return "Pick a microphone above, or enter an AVFoundation audio index (e.g. 0)."
    if plat == "win32":
        return "Pick a Windows microphone above (PortAudio uses native WASAPI; FFmpeg uses DirectShow)."
    return "Pick a PipeWire/PulseAudio source above, or enter 'alsa:<device>' for ALSA."


def microphone_permission_error(platform=None, stderr_detail=""):
    plat = _norm_platform(platform)
    detail = str(stderr_detail or "").strip()
    if detail:
        return f"Microphone capture stopped: {detail[:220]}"
    if plat == "darwin":
        return "Microphone unavailable or permission denied. Check macOS Privacy & Security > Microphone."
    if plat == "win32":
        return "Microphone unavailable or permission denied. Check Windows Settings > Privacy & security > Microphone."
    return "Microphone unavailable or permission denied. Check PipeWire/PulseAudio/ALSA input permissions."


def _validate_device_name(device):
    text = str(device or "").strip()
    if not text or len(text) > 160 or any(ord(c) < 32 for c in text):
        raise ValueError("Choose a valid microphone device index or name")
    return text


def _parse_dshow_devices(stderr_text):
    """Parse FFmpeg 4/5 section-header AND FFmpeg 6/7 inline ``(audio)`` DirectShow devices."""
    devices = []
    seen = set()
    in_audio_section = False
    for line in (stderr_text or "").splitlines():
        low = line.lower()
        if "directshow video devices" in low:
            in_audio_section = False
            continue
        if "directshow audio devices" in low:
            in_audio_section = True
            continue
        if "alternative name" in low:
            continue
        is_audio = "(audio)" in low or (in_audio_section and "(video)" not in low and "(none)" not in low)
        if not is_audio:
            continue
        m = re.search(r'"([^"]+)"', line)
        if m:
            name = m.group(1).strip()
            if name and name not in seen:
                seen.add(name)
                devices.append({"id": name, "name": name, "backend": "ffmpeg"})
    return devices


def _resolve_ffmpeg_input(device, *, platform, environ=None, dshow_devices=None):
    """Return ``(ffmpeg_format, ffmpeg_input)`` for macOS, Windows, or Linux."""
    plat = _norm_platform(platform)
    dev = _validate_device_name(default_microphone_device(plat) if device is None else device)
    if plat == "darwin":
        return "avfoundation", ":" + dev
    if plat == "win32":
        if dev.lower().startswith("wasapi:"):
            raise ValueError(
                "FFmpeg does not provide a WASAPI input demuxer; select the PortAudio (sounddevice) "
                "backend for WASAPI or pick a DirectShow microphone."
            )
        dshow_dev = dev[6:] if dev.lower().startswith("dshow:") else dev
        if dshow_dev.lower() in {"default", "audio=default"}:
            found = dshow_devices if dshow_devices is not None else [
                d for d in list_microphones(platform="win32", backend="ffmpeg", environ=environ)
                if d.get("id") and d["id"].lower() != "default"
            ]
            if not found:
                raise RuntimeError(
                    "No DirectShow microphone was detected by FFmpeg. Connect a microphone, pick it in the "
                    "Voice dialog, or install PortAudio (sounddevice) for native Windows WASAPI."
                )
            dshow_dev = found[0]["id"]
        inp = dshow_dev if dshow_dev.lower().startswith("audio=") else "audio=" + dshow_dev
        return "dshow", inp
    if plat == "linux":
        if dev.lower().startswith("alsa:"):
            return "alsa", dev[5:] or "default"
        pulse_dev = dev[6:] if dev.lower().startswith("pulse:") else dev
        return "pulse", pulse_dev or "default"
    raise ValueError(f"Unsupported audio capture platform: {plat}")


def microphone_command(device=None, *, platform=None, executable=None, environ=None, dshow_devices=None):
    """Build cross-platform ``ffmpeg`` argv capturing mono 24 kHz s16le PCM to stdout."""
    plat = _norm_platform(platform)
    ffmpeg = executable or audio_executable("ffmpeg", platform=plat, environ=environ)
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg executable was not found")
    fmt, inp = _resolve_ffmpeg_input(device, platform=plat, environ=environ, dshow_devices=dshow_devices)
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", fmt, "-i", inp, "-vn", "-ac", "1", "-ar", "24000", "-f", "s16le", "pipe:1",
    ]


def wav_record_command(out_wav, *, max_seconds=15, device=None, platform=None, executable=None,
                       environ=None, dshow_devices=None):
    """Build explicit cross-platform ``ffmpeg`` argv recording bounded 16 kHz mono WAV."""
    plat = _norm_platform(platform)
    ffmpeg = executable or audio_executable("ffmpeg", platform=plat, environ=environ)
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg executable was not found")
    fmt, inp = _resolve_ffmpeg_input(device, platform=plat, environ=environ, dshow_devices=dshow_devices)
    secs = max(1, min(300, int(max_seconds)))
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", fmt, "-i", inp, "-t", str(secs), "-vn", "-ac", "1", "-ar", "16000", "-y", str(out_wav),
    ]


def probe_audio_backends(platform=None, environ=None):
    """Probe available realtime audio capture/playback backends without opening any microphone."""
    plat = _norm_platform(platform)
    ffmpeg = audio_executable("ffmpeg", platform=plat, environ=environ)
    ffplay = audio_executable("ffplay", platform=plat, environ=environ)
    has_ffmpeg = bool(ffmpeg and ffplay)
    has_sd = _has_python_module("sounddevice")
    supported_os = plat in {"darwin", "win32", "linux"}
    if not supported_os:
        active = "none"
    elif plat == "win32" and has_sd:
        active = "sounddevice"  # Native WASAPI via PortAudio is most reliable on Windows.
    elif has_ffmpeg:
        active = "ffmpeg"
    elif has_sd:
        active = "sounddevice"
    else:
        active = "none"
    return {
        "platform": plat,
        "supported": supported_os,
        "ffmpeg": has_ffmpeg,
        "ffmpeg_path": ffmpeg or "",
        "ffplay_path": ffplay or "",
        "sounddevice": has_sd,
        "active": active,
        "ready": active != "none",
    }


def list_microphones(platform=None, backend="auto", timeout=4.0, environ=None):
    """Best-effort cross-platform list of available microphone devices (never opens a mic stream)."""
    plat = _norm_platform(platform)
    devices = []
    if backend in {"auto", "sounddevice"} and _has_python_module("sounddevice"):
        try:
            import sounddevice as sd
            for idx, info in enumerate(sd.query_devices()):
                if int(info.get("max_input_channels", 0)) > 0:
                    devices.append({"id": str(idx), "name": str(info.get("name") or f"Device {idx}"), "backend": "sounddevice"})
            if devices:
                return devices
        except Exception:  # noqa: BLE001
            pass

    ffmpeg = audio_executable("ffmpeg", platform=plat, environ=environ)
    if backend in {"auto", "ffmpeg"} and ffmpeg:
        try:
            if plat == "darwin":
                proc = child_process.run(
                    [ffmpeg, "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
                )
                in_audio = False
                for line in (proc.stderr or "").splitlines():
                    if "AVFoundation audio devices:" in line:
                        in_audio = True
                        continue
                    if in_audio:
                        m = re.search(r"\[(\d+)\]\s+(.+)$", line)
                        if m:
                            devices.append({"id": m.group(1), "name": m.group(2).strip(), "backend": "ffmpeg"})
            elif plat == "win32":
                proc = child_process.run(
                    [ffmpeg, "-hide_banner", "-f", "dshow", "-list_devices", "true", "-i", "dummy"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
                )
                devices.extend(_parse_dshow_devices(proc.stderr))
            elif plat == "linux" and shutil.which("pactl"):
                proc = child_process.run(
                    ["pactl", "list", "short", "sources"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
                )
                for line in (proc.stdout or "").splitlines():
                    cols = line.split("\t")
                    if len(cols) >= 2 and ".monitor" not in cols[1]:
                        devices.append({"id": cols[1], "name": cols[1], "backend": "ffmpeg"})
        except Exception:  # noqa: BLE001
            pass
    if not devices and plat != "win32":
        default_id = default_microphone_device(plat)
        devices.append({"id": default_id, "name": f"Default ({default_id})", "backend": "ffmpeg"})
    return devices


def _resample_pcm16_mono(raw_bytes, src_rate, dst_rate):
    """Fast linear PCM16 mono resampler when hardware does not support ``dst_rate`` natively."""
    if src_rate == dst_rate or len(raw_bytes) < 4:
        return raw_bytes
    src = array("h")
    src.frombytes(raw_bytes[: len(raw_bytes) // 2 * 2])
    n_src = len(src)
    n_dst = max(1, int(round(n_src * float(dst_rate) / float(src_rate))))
    out = array("h")
    scale = (n_src - 1) / max(1, n_dst - 1)
    for i in range(n_dst):
        pos = i * scale
        lo = int(pos)
        hi = min(lo + 1, n_src - 1)
        frac = pos - lo
        val = int(round(src[lo] * (1.0 - frac) + src[hi] * frac))
        out.append(max(-32768, min(32767, val)))
    return out.tobytes()


class SoundDeviceCapture:
    """PortAudio/``sounddevice`` mono PCM16 capture with hardware sample-rate negotiation."""

    def __init__(self, device=None, sample_rate=24000):
        import sounddevice as sd
        dev_arg = None
        if device is not None and str(device).strip() not in {"", "default"}:
            dev_arg = int(device) if str(device).isdigit() else str(device)
        self._target_rate = int(sample_rate)
        self._hw_rate = self._target_rate
        self._q = queue.Queue(maxsize=64)
        self._closed = False

        def _cb(indata, _frames, _time_info, _status):
            if not self._closed:
                try:
                    self._q.put_nowait(bytes(indata))
                except queue.Full:
                    pass

        try:
            self._stream = sd.RawInputStream(
                samplerate=self._target_rate, channels=1, dtype="int16",
                blocksize=max(256, self._target_rate // 20), device=dev_arg, callback=_cb,
            )
            self._stream.start()
        except Exception:
            info = sd.query_devices(dev_arg, kind="input")
            self._hw_rate = int(round(float(info.get("default_samplerate") or 48000)))
            self._stream = sd.RawInputStream(
                samplerate=self._hw_rate, channels=1, dtype="int16",
                blocksize=max(256, self._hw_rate // 20), device=dev_arg, callback=_cb,
            )
            self._stream.start()

    def read(self, _n=2400):
        while not self._closed:
            try:
                data = self._q.get(timeout=0.2)
                return _resample_pcm16_mono(data, self._hw_rate, self._target_rate)
            except queue.Empty:
                if not getattr(self._stream, "active", True):
                    self._closed = True
                    return b""
                continue
        return b""

    def close(self):
        self._closed = True
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:  # noqa: BLE001
            pass


class SoundDeviceSpeaker:
    """Thread-safe PortAudio/``sounddevice`` PCM16 playback stream."""

    def __init__(self, sample_rate=24000, channels=1):
        import sounddevice as sd
        self._lock = threading.Lock()
        self._closed = False
        self._stream = sd.RawOutputStream(samplerate=int(sample_rate), channels=int(channels), dtype="int16")
        self._stream.start()

    def write(self, data):
        with self._lock:
            if not self._closed:
                self._stream.write(data)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
