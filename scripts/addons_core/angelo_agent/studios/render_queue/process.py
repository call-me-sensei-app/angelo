# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform background Angelo -b subprocess controller (POSIX killpg + Windows Job Object + allowlisted env)."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys

# Strictly allowlisted env vars so worker never receives API keys, agent tokens, or credentials!
_ENV_ALLOWLIST_EXACT = frozenset({
    "PATH", "HOME", "USER", "USERNAME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
    "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "LC_CTYPE",
    "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
    "LD_LIBRARY_PATH", "VK_ICD_FILENAMES", "DRI_PRIME",
    "ONEAPI_DEVICE_SELECTOR", "SYCL_DEVICE_FILTER", "ROCR_VISIBLE_DEVICES",
    "__CF_USER_TEXT_ENCODING", "CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES",
})
_ENV_ALLOWLIST_PREFIXES = ("BLENDER_", "OCIO")


def build_sanitized_worker_env(source_env=None):
    """Return a clean environment dict stripping all tokens/secrets outside the strict allowlist."""
    src = os.environ if source_env is None else source_env
    clean = {}
    for k, v in src.items():
        ku = k.upper() if os.name == "nt" else k
        if ku in _ENV_ALLOWLIST_EXACT or any(ku.startswith(p) for p in _ENV_ALLOWLIST_PREFIXES):
            clean[k] = v
    return clean


def build_worker_command(angelo_binary, blend_path, worker_script, job_spec_path):
    """Build hardened argument-list command (no shell, autoexec disabled, offline mode, non-zero python exit code)."""
    exe = str(Path(angelo_binary).resolve())
    return [
        exe,
        "--background",
        "--disable-autoexec",
        "--offline-mode",
        "--python-exit-code",
        "1",
        str(Path(blend_path).resolve()),
        "--python",
        str(Path(worker_script).resolve()),
        "--",
        str(Path(job_spec_path).resolve()),
    ]


def configure_kernel32_job_api(k32):
    """Declare explicit 64-bit-safe ctypes argtypes/restype on kernel32 Job Object functions (prevents HANDLE truncation)."""
    import ctypes

    _HANDLE = ctypes.c_void_p
    _BOOL = ctypes.c_int
    _DWORD = ctypes.c_uint32
    _UINT = ctypes.c_uint32

    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.CreateJobObjectW.restype = _HANDLE
    k32.SetInformationJobObject.argtypes = [_HANDLE, ctypes.c_int, ctypes.c_void_p, _DWORD]
    k32.SetInformationJobObject.restype = _BOOL
    k32.AssignProcessToJobObject.argtypes = [_HANDLE, _HANDLE]
    k32.AssignProcessToJobObject.restype = _BOOL
    k32.TerminateJobObject.argtypes = [_HANDLE, _UINT]
    k32.TerminateJobObject.restype = _BOOL
    k32.CloseHandle.argtypes = [_HANDLE]
    k32.CloseHandle.restype = _BOOL
    return k32


class _WindowsJobHandle:
    """Win32 Job Object configured with KILL_ON_JOB_CLOSE so workers never orphan if foreground crashes."""

    def __init__(self):
        self.handle = None
        if sys.platform != "win32":
            return
        try:
            import ctypes

            k32 = configure_kernel32_job_api(ctypes.windll.kernel32)
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rt", "wt", "ot")]

            class _BASIC_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32),
                ]

            class _EXTENDED_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _BASIC_LIMIT),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = _EXTENDED_LIMIT()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            if not ok:
                k32.CloseHandle(job)
                return
            self.handle = job
        except Exception:
            self.handle = None

    def assign(self, popen_proc):
        if sys.platform != "win32" or not self.handle:
            return False
        try:
            import ctypes
            k32 = configure_kernel32_job_api(ctypes.windll.kernel32)
            return bool(k32.AssignProcessToJobObject(self.handle, ctypes.c_void_p(int(popen_proc._handle))))
        except Exception:
            return False

    def close(self):
        if sys.platform != "win32" or not self.handle:
            return
        try:
            import ctypes
            k32 = configure_kernel32_job_api(ctypes.windll.kernel32)
            k32.CloseHandle(self.handle)
        except Exception:
            pass
        self.handle = None

    def terminate_and_close(self):
        if sys.platform != "win32" or not self.handle:
            return
        try:
            import ctypes
            k32 = configure_kernel32_job_api(ctypes.windll.kernel32)
            k32.TerminateJobObject(self.handle, 1)
            k32.CloseHandle(self.handle)
        except Exception:
            pass
        self.handle = None


class ActiveWorkerHandle:
    """In-memory handle for a currently spawned background render worker (never kills by bare persisted PID)."""

    def __init__(self, job_id, proc, log_fh, win_job=None):
        self.job_id = job_id
        self.proc = proc
        self.log_fh = log_fh
        self.win_job = win_job

    def poll(self):
        rc = self.proc.poll()
        if rc is not None:
            self.close_io()
        return rc

    def close_io(self):
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            if self.log_fh is not None:
                self.log_fh.close()
        except Exception:
            pass
        self.log_fh = None
        if self.win_job is not None and self.proc.poll() is not None:
            self.win_job.close()

    def terminate_group(self, timeout_s=3.0):
        """Cleanly cancel the worker process group across macOS, Linux, and Windows."""
        try:
            if self.proc.poll() is not None:
                self.close_io()
                return True
            if sys.platform == "win32":
                if self.win_job is not None and self.win_job.handle:
                    self.win_job.terminate_and_close()
                else:
                    self.proc.terminate()
            else:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    self.proc.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            return True
        finally:
            self.close_io()


def spawn_worker(job_id, angelo_binary, blend_path, worker_script, job_spec_path, log_path):
    """Spawn a detached background Angelo worker with log-file stdout/stderr and stdin-EOF parent guard."""
    cmd = build_worker_command(angelo_binary, blend_path, worker_script, job_spec_path)
    env = build_sanitized_worker_env()
    log_p = Path(log_path)
    log_p.parent.mkdir(parents=True, exist_ok=True)
    log_fh = log_p.open("ab")
    kwargs = {
        "stdin": subprocess.PIPE,   # Kept open by foreground; EOF triggers clean worker shutdown on parent crash!
        "stdout": log_fh,           # Redirected to disk file so pipes NEVER deadlock!
        "stderr": subprocess.STDOUT,
        "env": env,
        "close_fds": True,
    }
    win_job = None
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        win_job = _WindowsJobHandle()
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, **kwargs)
    except Exception:
        log_fh.close()
        raise
    if win_job is not None:
        win_job.assign(proc)
    return ActiveWorkerHandle(job_id, proc, log_fh, win_job=win_job)
