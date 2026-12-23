# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform offline dictation engine discovery and execution (v3.3.0).

Supports user-selectable on-device engines across macOS, Windows, and Linux:
- ``os_native``: Bundled Angelo dictation helper (Apple Speech / Windows SAPI / Linux).
- ``whisper_cpp``: Local ``whisper.cpp`` CLI (``whisper-cli`` / ``whisper-cpp``) + local GGML/GGUF model.
- ``faster_whisper``: Local CTranslate2 ``faster-whisper`` package (honors offline/local-only mode).
- ``vosk_sherpa``: Local ``vosk`` KaldiRecognizer with an explicit local model directory.

Pure Python standard library (optional packages lazy-imported only when selected).
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import wave

from . import (
    child_process,
    component_packs_spec,
    managed_policy,
    owned_paths,
    product_env,
    voice_dictate,
)

DICTATION_ENGINE_IDS = ("auto", "os_native", "whisper_cpp", "faster_whisper", "vosk_sherpa")

DICTATION_ENGINES_META = {
    "auto": {"label": "Auto (Best available on-device engine)", "on_device": True},
    "os_native": {"label": "OS Native Speech", "on_device": True},
    "whisper_cpp": {"label": "whisper.cpp (Local model)", "on_device": True},
    "faster_whisper": {"label": "faster-whisper (Local model)", "on_device": True},
    "vosk_sherpa": {"label": "Vosk (Lightweight CPU model)", "on_device": True},
}

# Never match generic executable names like "main" on PATH.
_WHISPER_CLI_NAMES = ("whisper-cli", "whisper-cpp")
_WHISPER_NOISE_RE = re.compile(r"^\[(?:BLANK_AUDIO|MUSIC|APPLAUSE|LAUGHTER|SILENCE)\]$", re.IGNORECASE)


def find_whisper_cpp_cli(environ=None, platform=None):
    """Discover ``whisper.cpp`` CLI via ``ANGELO_WHISPER_CLI``, PATH, or standard install folders."""
    from . import voice_backends as vb
    env = os.environ if environ is None else environ
    plat = vb._norm_platform(platform)
    override, _ = product_env.lookup("WHISPER_CLI", env)
    if override:
        p = Path(os.path.expanduser(override.strip()))
        if p.is_file() and voice_dictate._is_executable_file(p, plat):
            return str(p)
        return None
    path_env = env.get("PATH")
    for name in _WHISPER_CLI_NAMES:
        cand = shutil.which(name, path=path_env)
        if cand:
            return cand
        if plat == "win32":
            cand_exe = shutil.which(name + ".exe", path=path_env)
            if cand_exe:
                return cand_exe
    if plat == "darwin":
        for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
            for name in _WHISPER_CLI_NAMES:
                cand = Path(prefix) / name
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand)
    return None


def _whisper_model_dirs(platform=None):
    from . import voice_backends as vb
    plat = vb._norm_platform(platform)
    home = Path(os.path.expanduser("~"))
    dirs = [home / ".local" / "share" / "whisper.cpp", home / ".cache" / "whisper", home / "models" / "whisper"]
    if plat == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            dirs.insert(0, Path(local_app) / "whisper.cpp")
    elif plat == "darwin":
        dirs.insert(0, home / "Library" / "Application Support" / "whisper.cpp")
    return dirs


def find_whisper_cpp_model(environ=None, platform=None):
    """Discover a local ``whisper.cpp`` GGML/GGUF model via ``ANGELO_WHISPER_MODEL`` or user dir."""
    env = os.environ if environ is None else environ
    override, _ = product_env.lookup("WHISPER_MODEL", env)
    if override:
        p = Path(os.path.expanduser(override.strip()))
        return str(p) if p.is_file() else None
    for folder in _whisper_model_dirs(platform=platform):
        if folder.is_dir():
            for f in sorted(folder.iterdir()):
                if f.is_file() and f.name.startswith("ggml-") and f.suffix in {".bin", ".gguf"}:
                    return str(f)
    return None


def find_vosk_model(environ=None):
    """Discover a local Vosk model directory via ``ANGELO_VOSK_MODEL``."""
    env = os.environ if environ is None else environ
    override, _ = product_env.lookup("VOSK_MODEL", env)
    if override:
        p = Path(os.path.expanduser(override.strip()))
        return str(p) if p.is_dir() else None
    return None


def whisper_cpp_command(wav_path, *, cli_path=None, model_path=None, locale=None, environ=None, platform=None):
    """Build validated argv for local offline ``whisper.cpp`` transcription."""
    cli = cli_path or find_whisper_cpp_cli(environ=environ, platform=platform)
    model = model_path or find_whisper_cpp_model(environ=environ, platform=platform)
    if not cli:
        raise FileNotFoundError("whisper.cpp CLI (whisper-cli) was not found; install whisper.cpp or set ANGELO_WHISPER_CLI")
    if not model or not Path(model).is_file():
        raise FileNotFoundError("whisper.cpp model file was not found; select a local ggml-*.bin/gguf file or set ANGELO_WHISPER_MODEL")
    argv = [str(cli), "-m", str(model), "-f", str(wav_path), "--no-timestamps"]
    lang = str(locale or "").strip().split("-", 1)[0].split("_", 1)[0].lower()
    if re.fullmatch(r"[a-z]{2,3}", lang):
        argv.extend(["-l", lang])
    else:
        argv.extend(["-l", "auto"])
    return argv


def _clean_whisper_output(stdout_text):
    parts = []
    for line in (stdout_text or "").splitlines():
        s = line.strip()
        if not s or _WHISPER_NOISE_RE.fullmatch(s):
            continue
        parts.append(s)
    return " ".join(parts)


def probe_dictation_engines(platform=None, binary=None, module=__file__, environ=None, cloud_stt_configured=False):
    """Return accurate, cross-platform availability report for all user-selectable dictation engines."""
    from . import voice_backends as vb
    plat = vb._norm_platform(platform)
    native_info = voice_dictate.dictation_backend(
        platform=plat, binary=binary, module=module, environ=environ, cloud_stt_configured=cloud_stt_configured,
    )
    native_ready = native_info["mode"] in voice_dictate.ON_DEVICE_HELPER_MODES
    w_cli = find_whisper_cpp_cli(environ=environ, platform=plat)
    w_model = find_whisper_cpp_model(environ=environ, platform=plat)
    has_fw = vb._has_python_module("faster_whisper")
    has_vosk = vb._has_python_module("vosk")
    vosk_model = find_vosk_model(environ=environ)

    engines = [
        {
            "id": "os_native",
            "label": DICTATION_ENGINES_META["os_native"]["label"],
            "on_device": True,
            "available": native_ready,
            "detail": (native_info["helper_path"] or "Ready") if native_ready else "Not available on this platform",
        },
        {
            "id": "whisper_cpp",
            "label": DICTATION_ENGINES_META["whisper_cpp"]["label"],
            "on_device": True,
            "available": bool(w_cli and w_model),
            "detail": (f"Ready ({Path(w_model).name})" if (w_cli and w_model)
                       else ("Found whisper-cli; choose a local GGML/GGUF model" if w_cli
                             else "Install whisper-cli and a local GGML/GGUF model")),
        },
        {
            "id": "faster_whisper",
            "label": DICTATION_ENGINES_META["faster_whisper"]["label"],
            "on_device": True,
            "available": has_fw,
            "detail": "Ready (select a local model folder for offline use)" if has_fw else "Optional: install faster-whisper",
        },
        {
            "id": "vosk_sherpa",
            "label": DICTATION_ENGINES_META["vosk_sherpa"]["label"],
            "on_device": True,
            "available": bool(has_vosk and vosk_model),
            "detail": (f"Ready ({Path(vosk_model).name})" if (has_vosk and vosk_model)
                       else ("Found vosk; set ANGELO_VOSK_MODEL or choose a local model folder" if has_vosk
                             else "Optional: install vosk and a local model folder")),
        },
    ]
    preferred = next((e["id"] for e in engines if e["available"]), "os_native")
    return {"platform": plat, "preferred": preferred, "engines": engines}


def _record_wav_with_sounddevice(out_wav, *, max_seconds, device, stop_event, cancel_event):
    from . import voice_backends as vb
    cap = vb.SoundDeviceCapture(device=device, sample_rate=16000)
    frames = []
    max_bytes = int(max_seconds) * 16000 * 2
    collected = 0
    try:
        while collected < max_bytes:
            if cancel_event is not None and cancel_event.is_set():
                return None
            if stop_event is not None and stop_event.is_set():
                break
            chunk = cap.read(3200)
            if not chunk:
                break
            frames.append(chunk)
            collected += len(chunk)
    finally:
        cap.close()
    if not frames:
        raise RuntimeError("No audio captured from PortAudio microphone")
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"".join(frames))
    return str(out_wav)


def _record_wav_for_dictation(out_wav, *, max_seconds=15, device=None, platform=None, environ=None,
                              stop_event=None, cancel_event=None, audio_backend="auto"):
    """Record bounded 16 kHz mono WAV via PortAudio or FFmpeg with cooperative early stop/cancel."""
    from . import voice_backends as vb
    plat = vb._norm_platform(platform)
    secs = max(1, min(300, int(max_seconds)))
    probe = vb.probe_audio_backends(platform=plat, environ=environ)
    use_sd = (
        audio_backend == "sounddevice"
        or (audio_backend == "auto" and probe["sounddevice"] and (plat == "win32" or not probe["ffmpeg_path"]))
    )
    if use_sd and probe["sounddevice"]:
        return _record_wav_with_sounddevice(
            out_wav, max_seconds=secs, device=device, stop_event=stop_event, cancel_event=cancel_event,
        )
    wav_cmd = vb.wav_record_command(out_wav, max_seconds=secs, device=device, platform=plat, environ=environ)
    owned_paths.require_runnable(wav_cmd[0])
    if stop_event is None and cancel_event is None:
        proc = child_process.run(
            wav_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=secs + 15, check=False,
        )
        if proc.returncode != 0 or not Path(out_wav).is_file():
            raise RuntimeError((proc.stderr or "Audio capture failed").strip())
        return str(out_wav)
    proc = child_process.popen(
        wav_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return None
            if stop_event is not None and stop_event.is_set():
                try:
                    if proc.stdin is not None:
                        proc.stdin.write(b"q\n")
                        proc.stdin.flush()
                except OSError:
                    proc.terminate()
                break
            try:
                proc.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue
        _out, err = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        _out, err = proc.communicate(timeout=5)
    if cancel_event is not None and cancel_event.is_set():
        return None
    if not Path(out_wav).is_file() or Path(out_wav).stat().st_size <= 44:
        msg = (err or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(msg or "Audio capture failed")
    return str(out_wav)


def _transcribe_vosk(wav_path, model_dir):
    import vosk
    model = vosk.Model(str(model_dir))
    with wave.open(str(wav_path), "rb") as wf:
        rec = vosk.KaldiRecognizer(model, wf.getframerate())
        parts = []
        while True:
            data = wf.readframes(4000)
            if not data:
                break
            if rec.AcceptWaveform(data):
                res = json.loads(rec.Result() or "{}")
                txt = str(res.get("text") or "").strip()
                if txt:
                    parts.append(txt)
        final_res = json.loads(rec.FinalResult() or "{}")
        txt = str(final_res.get("text") or "").strip()
        if txt:
            parts.append(txt)
    return " ".join(parts)


def run_dictation_with_engine(engine="auto", *, locale=None, on_device_only=True, max_seconds=30,
                              helper_path=None, cli_path=None, model_path=None, device=None,
                              platform=None, environ=None, stop_event=None, cancel_event=None,
                              audio_backend="auto"):
    """Run local voice dictation using the selected engine across macOS, Windows, and Linux."""
    from . import voice_backends as vb
    policy = managed_policy.current()
    if not policy.allow_voice:
        raise PermissionError(managed_policy.off_reason(policy, "allow_voice", managed_policy.VOICE_OFF))

    choice = str(engine or "auto").strip().lower()
    if choice == "auto":
        choice = probe_dictation_engines(platform=platform, environ=environ)["preferred"]

    if choice == "os_native":
        return voice_dictate.run_dictation_capture(
            helper_path=helper_path, locale=locale, on_device_only=on_device_only, max_seconds=max_seconds,
        )

    if choice == "whisper_cpp":
        with tempfile.TemporaryDirectory(prefix="angelo-dictate-") as td:
            wav = Path(td) / "capture.wav"
            recorded = _record_wav_for_dictation(
                wav, max_seconds=max_seconds, device=device, platform=platform, environ=environ,
                stop_event=stop_event, cancel_event=cancel_event, audio_backend=audio_backend,
            )
            if recorded is None:
                return ""
            argv = whisper_cpp_command(
                wav, cli_path=cli_path, model_path=model_path, locale=locale, environ=environ, platform=platform,
            )
            owned_paths.require_runnable(argv[0])
            proc = child_process.run(
                argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120, check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "whisper.cpp transcription failed").strip())
            return _clean_whisper_output(proc.stdout)

    if choice == "faster_whisper":
        if not vb._has_python_module("faster_whisper"):
            raise RuntimeError("faster-whisper is not installed in Angelo's Python environment.")
        local_only = bool(on_device_only or component_packs_spec.offline_mode(environ=environ))
        chosen_model = (model_path or "").strip()
        if local_only and not chosen_model:
            raise RuntimeError("Offline/on-device mode requires a local faster-whisper model folder in Model Path.")
        from faster_whisper import WhisperModel
        with tempfile.TemporaryDirectory(prefix="angelo-dictate-") as td:
            wav = Path(td) / "capture.wav"
            recorded = _record_wav_for_dictation(
                wav, max_seconds=max_seconds, device=device, platform=platform, environ=environ,
                stop_event=stop_event, cancel_event=cancel_event, audio_backend=audio_backend,
            )
            if recorded is None:
                return ""
            model = WhisperModel(chosen_model or "base", device="auto", compute_type="int8",
                                 local_files_only=local_only)
            lang = str(locale).split("-", 1)[0].split("_", 1)[0].lower() if locale else None
            segments, _info = model.transcribe(str(wav), language=lang)
            return " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "").strip())

    if choice == "vosk_sherpa":
        if not vb._has_python_module("vosk"):
            raise RuntimeError("vosk is not installed in Angelo's Python environment.")
        v_model = (model_path or "").strip() or find_vosk_model(environ=environ)
        if not v_model or not Path(v_model).is_dir():
            raise RuntimeError("Choose a local Vosk model folder in Model Path or set ANGELO_VOSK_MODEL.")
        with tempfile.TemporaryDirectory(prefix="angelo-dictate-") as td:
            wav = Path(td) / "capture.wav"
            recorded = _record_wav_for_dictation(
                wav, max_seconds=max_seconds, device=device, platform=platform, environ=environ,
                stop_event=stop_event, cancel_event=cancel_event, audio_backend=audio_backend,
            )
            if recorded is None:
                return ""
            return _transcribe_vosk(wav, v_model)

    raise ValueError(f"Unsupported dictation engine: {choice}")


from . import grant_guard as _grant_guard  # noqa: E402
run_dictation_with_engine = _grant_guard.entry(run_dictation_with_engine)
