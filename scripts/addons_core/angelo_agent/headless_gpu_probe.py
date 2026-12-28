# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified cross-platform headless GPU/offscreen capability probe (macOS, Windows, Linux; NO_NUMPY_OK).

Single source of truth shared by ``worker_host``, ``blockout_video_ops``, and ``server_worker_session``
so headless EEVEE/Workbench fallback decisions never diverge by OS-specific ad-hoc checks.
"""

import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform as _platform_mod
import sys
import tempfile
import threading

_LOCK = threading.Lock()
_CACHED_VERDICTS = {}  # bool(use_child_probe) -> (usable: bool, reason: str)
_VERDICT_CACHE_SCHEMA = 1
_VERDICT_CACHE_FILE = "gpu_verdict_v1.json"


def _has_qa_switch(environ=None):
    env = os.environ if environ is None else environ
    return any(str(k).startswith("ANGELO_QA_") and str(v or "").strip() for k, v in env.items())


def persistent_cache_dir(*, environ=None, platform=None):
    """Return cross-platform per-user cache directory for headless GPU verdict & shader pipeline caches."""
    env = os.environ if environ is None else environ
    override = str(env.get("ANGELO_GPU_CACHE_DIR") or "").strip()
    if override:
        base = Path(override)
    else:
        plat = str(platform or sys.platform).lower()
        if plat == "darwin":
            base = Path.home() / "Library" / "Caches" / "Angelo" / "headless_gpu"
        elif plat == "win32":
            local_app = str(env.get("LOCALAPPDATA") or "").strip()
            root = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
            base = root / "Angelo" / "Cache" / "headless_gpu"
        else:
            xdg = str(env.get("XDG_CACHE_HOME") or "").strip()
            root = Path(xdg) if xdg else (Path.home() / ".cache")
            base = root / "angelo" / "headless_gpu"
    try:
        base.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(base, 0o700)
            except OSError:
                pass
    except OSError:
        return None
    return base


def _driver_fingerprint(plat, env):
    parts = [plat, _platform_mod.machine() or ""]
    if plat.startswith("linux"):
        nv = Path("/proc/driver/nvidia/version")
        try:
            if nv.is_file():
                parts.append("nv:" + nv.read_text(encoding="utf-8", errors="ignore").strip()[:160])
        except OSError:
            pass
        try:
            for node in sorted(Path("/sys/class/drm").glob("renderD*/device/uevent"))[:4]:
                parts.append(node.parent.parent.name + ":" + node.read_text(encoding="utf-8", errors="ignore").strip()[:120])
        except OSError:
            pass
        parts.append("disp:" + str(env.get("DISPLAY") or ""))
        parts.append("wl:" + str(env.get("WAYLAND_DISPLAY") or ""))
    elif plat == "darwin":
        parts.append("mac:" + (_platform_mod.mac_ver()[0] or ""))
    elif plat == "win32":
        parts.append("win:" + (_platform_mod.version() or ""))
        sysroot = str(env.get("SystemRoot") or env.get("SYSTEMROOT") or "C:\\Windows")
        gl_dll = Path(sysroot) / "System32" / "opengl32.dll"
        try:
            st = gl_dll.stat()
            parts.append(f"gl:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            pass
    return "|".join(parts)


def gpu_verdict_fingerprint(binary_path, *, platform=None, environ=None):
    """Key persistent GPU verdict cache by (binary path/mtime/size, platform, driver/display state)."""
    env = os.environ if environ is None else environ
    plat = str(platform or sys.platform).lower()
    h = hashlib.sha256()
    h.update(f"v{_VERDICT_CACHE_SCHEMA}:".encode("ascii"))
    bp = str(binary_path or "")
    try:
        st = Path(bp).stat()
        h.update(f"{Path(bp).resolve()}:{st.st_mtime_ns}:{st.st_size}|".encode("utf-8", errors="replace"))
    except OSError:
        h.update(f"{bp}:missing|".encode("utf-8", errors="replace"))
    h.update(_driver_fingerprint(plat, env).encode("utf-8", errors="replace"))
    return h.hexdigest()[:32]


def read_cached_gpu_verdict(binary_path, *, platform=None, environ=None):
    """Return ``(True, '')`` on a valid persistent cache hit, else ``None`` (never caches QA or CPU overrides)."""
    env = os.environ if environ is None else environ
    if not binary_path or str(env.get("ANGELO_GPU_PROBE_NO_CACHE") or "").strip() == "1":
        return None
    if _has_qa_switch(env) or cpu_only_override(env):
        return None
    cache_dir = persistent_cache_dir(environ=env, platform=platform)
    if cache_dir is None:
        return None
    path = cache_dir / _VERDICT_CACHE_FILE
    try:
        if not path.is_file() or path.is_symlink():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        fp = gpu_verdict_fingerprint(binary_path, platform=platform, environ=env)
        if (isinstance(data, dict) and data.get("schema") == _VERDICT_CACHE_SCHEMA
                and data.get("fingerprint") == fp and data.get("usable") is True):
            return True, ""
    except (OSError, ValueError):
        pass
    return None


def write_cached_gpu_verdict(binary_path, usable, why="", *, platform=None, environ=None):
    """Persist positive offscreen GPU probe verdicts atomically across sessions (skips QA/override runs)."""
    env = os.environ if environ is None else environ
    if not usable or not binary_path or str(env.get("ANGELO_GPU_PROBE_NO_CACHE") or "").strip() == "1":
        return False
    if _has_qa_switch(env) or cpu_only_override(env):
        return False
    cache_dir = persistent_cache_dir(environ=env, platform=platform)
    if cache_dir is None:
        return False
    path = cache_dir / _VERDICT_CACHE_FILE
    payload = {
        "schema": _VERDICT_CACHE_SCHEMA,
        "fingerprint": gpu_verdict_fingerprint(binary_path, platform=platform, environ=env),
        "usable": True,
        "reason": str(why or ""),
    }
    try:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fd, tmp = tempfile.mkstemp(prefix=".gpuv_", suffix=".tmp", dir=str(cache_dir))
        try:
            os.write(fd, raw)
            os.close(fd)
            fd = -1
            if os.name != "nt":
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
            os.replace(tmp, path)
            tmp = None
            return True
        finally:
            if fd >= 0:
                try: os.close(fd)
                except OSError: pass
            if tmp is not None:
                try: os.unlink(tmp)
                except OSError: pass
    except OSError:
        return False


def shader_cache_env(environ=None, platform=None):
    """Return cross-platform GPU shader pipeline cache env vars so headless workers reuse compiled shaders."""
    env = os.environ if environ is None else environ
    if str(env.get("ANGELO_DISABLE_SHADER_CACHE") or "").strip() == "1":
        return {}
    cache_dir = persistent_cache_dir(environ=env, platform=platform)
    if cache_dir is None:
        return {}
    plat = str(platform or sys.platform).lower()
    shaders_root = cache_dir / "shaders"
    blender_cache = cache_dir / "blender_cache"
    subdirs = [shaders_root, blender_cache]
    out = {}
    if not env.get("BLENDER_USER_CACHE"):
        out["BLENDER_USER_CACHE"] = str(blender_cache)
    if plat.startswith("linux"):
        nv_dir, mesa_dir, amd_dir = shaders_root / "nvidia", shaders_root / "mesa", shaders_root / "amd_vk"
        subdirs.extend((nv_dir, mesa_dir, amd_dir))
        out.setdefault("__GL_SHADER_DISK_CACHE", env.get("__GL_SHADER_DISK_CACHE") or "1")
        out.setdefault("__GL_SHADER_DISK_CACHE_SKIP_CLEANUP", env.get("__GL_SHADER_DISK_CACHE_SKIP_CLEANUP") or "1")
        out.setdefault("__GL_SHADER_DISK_CACHE_PATH", env.get("__GL_SHADER_DISK_CACHE_PATH") or str(nv_dir))
        out.setdefault("MESA_SHADER_CACHE_DISABLE", env.get("MESA_SHADER_CACHE_DISABLE") or "false")
        out.setdefault("MESA_SHADER_CACHE_DIR", env.get("MESA_SHADER_CACHE_DIR") or str(mesa_dir))
        out.setdefault("AMD_VK_PIPELINE_CACHE_PATH", env.get("AMD_VK_PIPELINE_CACHE_PATH") or str(amd_dir))
    elif plat == "win32":
        nv_dir, amd_dir = shaders_root / "nvidia", shaders_root / "amd_vk"
        subdirs.extend((nv_dir, amd_dir))
        out.setdefault("__GL_SHADER_DISK_CACHE", env.get("__GL_SHADER_DISK_CACHE") or "1")
        out.setdefault("__GL_SHADER_DISK_CACHE_SKIP_CLEANUP", env.get("__GL_SHADER_DISK_CACHE_SKIP_CLEANUP") or "1")
        out.setdefault("__GL_SHADER_DISK_CACHE_PATH", env.get("__GL_SHADER_DISK_CACHE_PATH") or str(nv_dir))
        out.setdefault("AMD_VK_PIPELINE_CACHE_PATH", env.get("AMD_VK_PIPELINE_CACHE_PATH") or str(amd_dir))
    elif plat == "darwin":
        mtl_dir = shaders_root / "metal"
        subdirs.append(mtl_dir)
        out.setdefault("MTL_SHADER_CACHE_DIR", env.get("MTL_SHADER_CACHE_DIR") or str(mtl_dir))
    for d in subdirs:
        try:
            d.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try: os.chmod(d, 0o700)
                except OSError: pass
        except OSError:
            pass
    return out


def reset_cache():
    """Clear per-process probe verdicts (primarily for unit tests)."""
    with _LOCK:
        _CACHED_VERDICTS.clear()


def cpu_only_override(environ=None):
    """Return a non-empty reason string when environment policy disables headless GPU on any OS."""
    env = os.environ if environ is None else environ
    for var in ("ANGELO_HEADLESS_CPU_ONLY", "ANGELO_DISABLE_HEADLESS_GPU", "ANGELO_CPU_ONLY"):
        if str(env.get(var, "")).strip() == "1":
            return f"headless GPU disabled by environment policy ({var}=1)"
    return ""


def fast_offscreen_available(*, platform=None, environ=None):
    """Fast non-spawning check for whether offscreen GPU rendering can run in ``--background`` on this OS.

    Returns ``(usable: bool, reason: str)`` consistently across macOS, Windows, and Linux:
    * Respects ``ANGELO_HEADLESS_CPU_ONLY=1`` / ``ANGELO_DISABLE_HEADLESS_GPU=1`` / ``ANGELO_CPU_ONLY=1``.
    * Linux: verifies ``libEGL.so.1`` and either an active display or a GPU render node.
    * macOS/Windows: fast check verifies runtime library presence; pass ``use_child_probe=True`` with
      ``bpy_module`` to confirm an actual offscreen draw (detects GPU-less VMs on all 3 OSes).
    """
    env = os.environ if environ is None else environ
    plat = str(platform or sys.platform).lower()

    override = cpu_only_override(env)
    if override:
        return False, override

    if plat.startswith("linux"):
        try:
            ctypes.CDLL("libEGL.so.1")
        except OSError:
            return False, "libEGL.so.1 is unavailable on this Linux host"
        if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
            return True, ""
        if Path("/dev/nvidia0").exists() or any(Path("/dev/dri").glob("renderD*")):
            return True, ""
        return False, "no Linux display server or GPU render node (/dev/nvidia0, /dev/dri/renderD*)"

    if plat == "darwin":
        if Path("/System/Library/Frameworks/Metal.framework").exists():
            return True, ""
        return False, "Metal.framework is unavailable on this macOS host"

    if plat == "win32":
        try:
            ctypes.WinDLL("opengl32.dll")
            return True, ""
        except (AttributeError, OSError):
            return False, "opengl32.dll is unavailable on this Windows host"

    return False, f"unsupported platform {plat!r} for headless offscreen GPU"


def can_use_headless_eevee(bpy_module=None, *, platform=None, environ=None, use_child_probe=False):
    """Return True iff offscreen EEVEE/Workbench can safely run in the current process.

    Cache is keyed by ``bool(use_child_probe)`` so a fast probe never poisons a later child-probe check.
    """
    if bpy_module is not None and not getattr(getattr(bpy_module, "app", None), "background", False):
        return True
    cache_key = bool(use_child_probe)
    use_cache = (platform is None and environ is None)
    if use_cache:
        with _LOCK:
            cached = _CACHED_VERDICTS.get(cache_key)
            if cached is not None:
                return cached[0]

    usable, why = fast_offscreen_available(platform=platform, environ=environ)
    if usable and use_child_probe and bpy_module is not None:
        from . import worker_host
        usable, why = worker_host.offscreen_draw_usable(bpy_module)

    if use_cache:
        with _LOCK:
            _CACHED_VERDICTS[cache_key] = (bool(usable), str(why))
    return bool(usable)
