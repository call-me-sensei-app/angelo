# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a worker Blender is started (``worker_process``): its command line, the running Angelo's own program and the
worker's script beside this add-on, and the process start itself. ``worker_process`` imports these by name, so its
callers and its tests' stand-ins (``worker_process.start_process``, ``worker_process.default_binary``) are as before.
"""

import subprocess
from pathlib import Path

from . import app_launch


def worker_command(binary, script, part, channel, private):
    return [str(binary), "--background", "--factory-startup", "--disable-autoexec", "--offline-mode",
            "--python-exit-code", "1", "--python", str(script), "--", "--worker", "--channel", channel,
            "--file", str(part), "--private", str(private)]


def default_binary():
    """The running Angelo's own executable, from C (``BKE_appdir_program_path``: set once at startup, read-only in
    the app), or next to the bundled Python when invoked outside Blender (MCP launcher / standalone CLI)."""
    try:
        import bpy
        return Path(bpy.app.binary_path)
    except ImportError:
        from .headless_window import angelo_binary
        return angelo_binary()


def default_script():
    """The worker's script: the one beside this add-on's own file."""
    return Path(__file__).resolve().parents[2] / "angelo" / "angelo_headless.py"


def start_process(command, options, platform):
    """Start a worker's process: Python's own start (Windows: a Job Object, so stopping ends its whole tree), with the
    environment another Angelo needs (app_launch.child_environment + persistent cross-platform GPU shader caches)."""
    from . import headless_gpu_probe
    child_env = app_launch.child_environment(options.get("env"), command[0], platform)
    if isinstance(child_env, dict):
        shader_vars = headless_gpu_probe.shader_cache_env(child_env, platform=platform)
        if shader_vars:
            child_env = dict(child_env)
            for k, v in shader_vars.items():
                child_env.setdefault(k, v)
        # Seed persistent Cycles GPU render-device.json into ephemeral angw-* worker state dirs so headless
        # Cycles immediately uses OptiX/CUDA/HIP/Metal/oneAPI without child probe overhead or CPU fallback.
        w_state = child_env.get("ANGELO_STATE_DIR")
        cache_dir = headless_gpu_probe.persistent_cache_dir(environ=child_env, platform=platform)
        if w_state and cache_dir is not None:
            try:
                import shutil
                dst = Path(w_state) / "render-device.json"
                cached_rd = cache_dir / "render-device.json"
                if not dst.exists() and cached_rd.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cached_rd, dst)
            except OSError:
                pass
    options = dict(options, env=child_env)
    if platform == "win32":
        from .child_process import popen
        return popen(command, **options)
    return subprocess.Popen(command, **options)
