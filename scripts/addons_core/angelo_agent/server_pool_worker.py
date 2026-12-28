# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib helpers for ``server_pool``: RSS measurement, worker command/env, and input staging."""

import base64
import binascii
import inspect
import os
from pathlib import Path
import shutil
import sys

from . import child_process, essential_environment, shared_replace

HEADLESS_SCRIPT = "angelo_headless.py"
DEFAULT_WORKERS = 2
DEFAULT_READY_TIMEOUT = 120.0
DEFAULT_JOB_TIMEOUT = 300.0
DEFAULT_MAX_JOBS_PER_WORKER = 64
DEFAULT_MAX_WORKER_RSS_MB = 1536
DEFAULT_HARD_WORKER_RSS_MB = 0
DEFAULT_MAX_TOTAL_RSS_MB = 0
DEFAULT_IDLE_REAP_SECONDS = 0.0
DEFAULT_MAX_INLINE_BYTES = 16 * 1024 * 1024

KEEP_ENVIRONMENT = (
    "XDG_RUNTIME_DIR", "DISPLAY", "WAYLAND_DISPLAY", "CFFIXED_USER_HOME",
    "CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES",
    "__GLX_VENDOR_LIBRARY_NAME", "__EGL_VENDOR_LIBRARY_FILENAMES",
    "ANGELO_DISABLE_KEYCHAIN", "ANGELO_DISABLE_LOCAL_CLI",
    "ANGELO_AGENT_RUNTIME", "ANGELO_QA_DIR",
    "ANGELO_HEADLESS_UNDO_STEPS", "ANGELO_HEADLESS_UNDO_MEMORY_MB",
    "ANGELO_HEADLESS_MEMORY_CACHE_MB",
    "ANGELO_MEMORY_LIMIT_MB",
    "ANGELO_CACHE_DIR",
    "ANGELO_CPU_ONLY",
    "ANGELO_FRAME_STORE",
    "ANGELO_FRAME_STORE_MAX_MB",
    "ANGELO_FFMPEG_BIN",
    "ANGELO_FFPROBE_BIN",
    "ANGELO_FFMPEG_HW",
    "ANGELO_FFMPEG_HW_DEC",
    "ANGELO_FFMPEG_FAST_CSC",
)

# Inline base64 payload keys staged to confined files inside job_dir before sending over
# the 1 MiB worker IPC frame limit: (b64_key, path_key, staged_filename).
_INLINE_STAGE_SPECS = (
    ("blend_b64", "input_blend", "staged_input.blend"),
    ("glb_b64", "input_glb", "staged_input.glb"),
    ("scalp_glb_b64", "scalp_glb", "staged_scalp.glb"),
)


class ServerPoolError(RuntimeError):
    """Raised when a warm server worker fails to start, times out, or closes mid-job."""

    def __init__(self, message, code="WORKER_ERROR"):
        super().__init__(message)
        self.code = code


def process_rss_mb(pid):
    """Return live Resident Set Size (MiB) for ``pid`` using pure stdlib, or None if unreadable."""
    if not pid or int(pid) <= 0:
        return None
    pid_i = int(pid)
    if sys.platform.startswith("linux"):
        try:
            rss_kb = 0
            swap_kb = 0
            for line in shared_replace.read_text(f"/proc/{pid_i}/status", encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    rss_kb = int(line.split()[1])
                elif line.startswith("VmSwap:"):
                    swap_kb = int(line.split()[1])
            return round((rss_kb + swap_kb) / 1024.0, 2) if (rss_kb or swap_kb) else None
        except (OSError, ValueError, IndexError):
            return None
    if sys.platform == "darwin":
        try:
            proc = child_process.run(
                ["ps", "-o", "rss=", "-p", str(pid_i)],
                capture_output=True, text=True, timeout=2.0,
            )
            out = (proc.stdout or "").strip()
            return round(int(out) / 1024.0, 2) if (proc.returncode == 0 and out) else None
        except Exception:  # noqa: BLE001
            return None
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = k32.OpenProcess(0x0400 | 0x0010, False, pid_i)
            if not handle:
                return None
            try:
                pmc = _PROCESS_MEMORY_COUNTERS_EX()
                pmc.cb = ctypes.sizeof(pmc)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                    used = pmc.PrivateUsage or pmc.WorkingSetSize
                    return round(used / (1024.0 * 1024.0), 2)
            finally:
                k32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return None
    return None


def server_worker_command(binary, script, channel_arg, workspace_root, private_dir,
                          allowed_input_roots=(), *, stateful=False, hard_rss_mb=0):
    """Build the command line for a headless warm server worker process."""
    cmd = [
        str(binary),
        "--background",
    ]
    limit_mb = int(round(float(hard_rss_mb or 0.0)))
    if limit_mb > 0:
        cmd.extend(["--memory-limit", str(limit_mb)])
    cmd.extend([
        "--factory-startup",
        "--disable-autoexec",
        "--offline-mode",
        "--python-exit-code", "1",
        "--python", str(script),
        "--",
        "--server-worker",
        "--channel", str(channel_arg),
        "--workspace", str(workspace_root),
        "--private", str(private_dir),
    ])
    if stateful:
        cmd.append("--stateful")
    for root in allowed_input_roots:
        cmd.extend(["--allow-input-root", str(root)])
    return cmd


def default_headless_script():
    """Return path to shipped ``angelo_headless.py`` beside ``addons_core``."""
    return Path(__file__).resolve().parents[2] / "angelo" / HEADLESS_SCRIPT


def worker_environment(environ, private_dir, platform=None, *, cpu_only=False,
                       shader_cache_dir=None, workspace_root=None):
    """Build a stripped environment isolated in ``private_dir`` for a headless worker."""
    env = dict(essential_environment.environment(KEEP_ENVIRONMENT, environ, platform))
    for key, val in environ.items():
        if key.startswith("LC_"):
            env[key] = val
    state_dir = Path(private_dir) / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    env["ANGELO_HEADLESS"] = "1"
    env["ANGELO_DISABLE_KEYCHAIN"] = "1"
    env["ANGELO_AGENT_RUNTIME"] = "off"
    env["ANGELO_STATE_DIR"] = str(state_dir)
    env["HOME"] = str(Path(private_dir) / "home")
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
    if workspace_root:
        env.setdefault("ANGELO_FRAME_STORE", str((Path(workspace_root).resolve() / "_frame_store").resolve()))
    if cpu_only:
        env["ANGELO_CPU_ONLY"] = "1"
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["HIP_VISIBLE_DEVICES"] = ""
        env["ZE_AFFINITY_MASK"] = ""
        env.pop("NVIDIA_VISIBLE_DEVICES", None)
    else:
        cache_root = shader_cache_dir or environ.get("ANGELO_CACHE_DIR", "").strip()
        if cache_root:
            from .server_gpu_pool import configure_shader_cache_env
            configure_shader_cache_env(env, cache_root)
    from . import perf_flags
    env.update(perf_flags.carried_worker_env(environ))
    return env


def stage_inline_inputs(payload, job_dir, *, max_bytes=DEFAULT_MAX_INLINE_BYTES):
    """Decode inline base64 scene blobs into confined files inside ``job_dir``.

    Allows HTTP clients to send multi-MiB ``blend_b64`` / ``glb_b64`` / ``scalp_glb_b64``
    payloads without hitting the 1 MiB worker IPC frame ceiling.
    """
    if not isinstance(payload, dict) or not job_dir:
        return dict(payload or {})
    out = dict(payload)
    root = Path(job_dir).resolve()
    staged_up = out.pop("_staged_upload_path", None)
    staged_ext = str(out.pop("_staged_upload_ext", ".blend") or ".blend").lower()
    if staged_up:
        allowed_exts = {
            ".blend", ".fbx", ".glb", ".gltf", ".usd", ".usdc", ".usda", ".usdz",
            ".obj", ".abc", ".stl", ".ply", ".step", ".stp", ".iges", ".igs", ".dxf", ".dwg", ".3dm", ".ifc",
        }
        if staged_ext not in allowed_exts:
            raise ServerPoolError(f"Unsupported staged upload extension: {staged_ext!r}", code="INVALID_INPUT")
        src_p = Path(str(staged_up)).resolve()
        uploads_dir = (root.parent / "_uploads").resolve()
        if not src_p.is_relative_to(uploads_dir) or not src_p.is_file():
            raise ServerPoolError("Refused staged upload outside confined workspace/_uploads", code="INVALID_INPUT")
        if src_p.stat().st_size > 256 * 1024 * 1024:
            raise ServerPoolError("Staged upload exceeds maximum allowed size", code="PAYLOAD_TOO_LARGE")
        root.mkdir(parents=True, exist_ok=True)
        fname = f"_uploaded_scene{staged_ext}"
        dest = (root / fname).resolve()
        if not dest.is_relative_to(root):
            raise ServerPoolError("Refused uploaded path outside job_dir", code="INVALID_INPUT")
        try:
            shared_replace.replace(src_p, dest)
        except OSError:
            tmp_dest = dest.with_name(f".angelo_up_{fname}")
            try:
                with shared_replace.open_file(src_p, nofollow=True) as sfh, open(tmp_dest, "wb") as dfh:
                    shutil.copyfileobj(sfh, dfh, 1024 * 1024)
                shared_replace.replace(tmp_dest, dest)
                src_p.unlink(missing_ok=True)
            except Exception:
                tmp_dest.unlink(missing_ok=True)
                raise
        if staged_ext == ".blend":
            out["input_blend"] = fname
        elif staged_ext in {".glb", ".gltf"}:
            out["input_glb"] = fname
        else:
            out["input_file"] = fname
    for b64_key, path_key, filename in _INLINE_STAGE_SPECS:
        raw_b64 = out.get(b64_key)
        if not raw_b64:
            continue
        if not isinstance(raw_b64, str):
            raise ServerPoolError(f"{b64_key} must be a base64 string", code="INVALID_INPUT")
        # Quick pre-check before allocating full decoded bytes (~4/3 expansion).
        if len(raw_b64) > ((max_bytes * 4) // 3) + 64:
            raise ServerPoolError(
                f"{b64_key} exceeds maximum allowed size ({max_bytes} bytes)",
                code="PAYLOAD_TOO_LARGE",
            )
        try:
            blob = base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ServerPoolError(f"Invalid base64 in {b64_key}: {exc}", code="INVALID_INPUT") from None
        if len(blob) > max_bytes:
            raise ServerPoolError(
                f"{b64_key} decoded size exceeds limit ({max_bytes} bytes)",
                code="PAYLOAD_TOO_LARGE",
            )
        root.mkdir(parents=True, exist_ok=True)
        dest = (root / filename).resolve()
        if not dest.is_relative_to(root):
            raise ServerPoolError("Refused staged path outside job_dir", code="INVALID_INPUT")
        dest.write_bytes(blob)
        out.pop(b64_key, None)
        out[path_key] = filename
    return out


def read_log_tail(log_path, max_chars=800):
    """Read the final ``max_chars`` characters from a worker stderr log using a bounded seek."""
    if not log_path:
        return ""
    try:
        path = Path(log_path)
        size = path.stat().st_size
        read_bytes = max(int(max_chars) * 4, 4096)
        with shared_replace.open_file(path) as fh:
            if size > read_bytes:
                fh.seek(size - read_bytes)
            raw = fh.read(read_bytes)
        return raw.decode("utf-8", errors="replace")[-max_chars:].strip()
    except OSError:
        return ""


def factory_accepts(factory, param_name):
    """Return True if ``factory`` accepts keyword argument ``param_name``."""
    try:
        sig = inspect.signature(factory)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == param_name:
            return True
    return False
