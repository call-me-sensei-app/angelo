# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform interactive GUI memory pressure monitor & smart host-RAM undo cap (NO_NUMPY_OK)."""

from __future__ import annotations

import ctypes
import gc
import os
import platform
import subprocess
import sys

_PRESSURE_WARN_PCT = 78.0
_PRESSURE_HIGH_PCT = 88.0
_PRESSURE_CRIT_PCT = 94.0
_UNDO_MEM_MIN_MB = 1024
_UNDO_MEM_MAX_MB = 8192
_STARTUP_UNDO_APPLIED = False


def _linux_cgroup_memory_clamp(tot: int, avail: int) -> tuple[int, int]:
    """Clamp Linux host RAM to cgroup v2 or v1 container memory limits when active."""
    try:
        # cgroup v2
        if os.path.isfile("/sys/fs/cgroup/memory.max"):
            raw_max = open("/sys/fs/cgroup/memory.max", "r", encoding="ascii").read().strip()
            if raw_max.isdigit():
                cmax = int(raw_max)
                if 0 < cmax < tot:
                    tot = cmax
                    if os.path.isfile("/sys/fs/cgroup/memory.current"):
                        cur = int(open("/sys/fs/cgroup/memory.current", "r", encoding="ascii").read().strip() or "0")
                        avail = min(avail, max(0, tot - cur))
                    else:
                        avail = min(avail, tot)
            return tot, avail
        # cgroup v1
        v1_lim = "/sys/fs/cgroup/memory/memory.limit_in_bytes"
        if os.path.isfile(v1_lim):
            cmax = int(open(v1_lim, "r", encoding="ascii").read().strip() or "0")
            if 0 < cmax < tot:
                tot = cmax
                v1_use = "/sys/fs/cgroup/memory/memory.usage_in_bytes"
                if os.path.isfile(v1_use):
                    cur = int(open(v1_use, "r", encoding="ascii").read().strip() or "0")
                    avail = min(avail, max(0, tot - cur))
                else:
                    avail = min(avail, tot)
    except Exception:
        pass
    return tot, avail


def system_memory_bytes() -> tuple[int, int]:
    """Return ``(total_bytes, available_bytes)`` cross-platform on macOS, Windows & Linux (0 if unknown)."""
    plat = sys.platform
    try:
        if plat == "linux":
            info = {}
            with open("/proc/meminfo", "r", encoding="ascii", errors="ignore") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].endswith(":"):
                        info[parts[0][:-1]] = int(parts[1]) * 1024
            tot = info.get("MemTotal", 0)
            avail = info.get("MemAvailable", info.get("MemFree", 0))
            return _linux_cgroup_memory_clamp(tot, avail)
        if plat == "win32":
            class _MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MEMSTAT()
            st.dwLength = ctypes.sizeof(_MEMSTAT)
            fn = ctypes.windll.kernel32.GlobalMemoryStatusEx
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_int
            if fn(ctypes.byref(st)):
                return int(st.ullTotalPhys), int(st.ullAvailPhys)
        if plat == "darwin":
            libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            tot = ctypes.c_uint64(0)
            sz = ctypes.c_size_t(ctypes.sizeof(tot))
            if libc.sysctlbyname(b"hw.memsize", ctypes.byref(tot), ctypes.byref(sz), None, 0) != 0:
                tot.value = 0
            page_sz = os.sysconf("SC_PAGE_SIZE")
            val = ctypes.c_uint32(0)
            psz = ctypes.c_size_t(4)
            avail = 0
            # Include inactive pages alongside free, speculative & purgeable to match macOS real reclaimable headroom.
            for key in (
                b"vm.page_free_count",
                b"vm.page_inactive_count",
                b"vm.page_speculative_count",
                b"vm.page_purgeable_count",
            ):
                val.value = 0
                psz.value = 4
                if libc.sysctlbyname(key, ctypes.byref(val), ctypes.byref(psz), None, 0) == 0:
                    avail += int(val.value) * page_sz
            if avail == 0 and tot.value > 0:
                out = subprocess.check_output(["vm_stat"], text=True, timeout=1.0)
                pages = 0
                for ln in out.splitlines():
                    if any(k in ln for k in ("Pages free:", "Pages inactive:", "Pages speculative:", "Pages purgeable:")):
                        num = ln.split(":")[-1].strip().rstrip(".")
                        if num.isdigit():
                            pages += int(num)
                avail = pages * page_sz
            return int(tot.value), int(min(tot.value, avail)) if tot.value else int(avail)
    except Exception:
        pass
    return 0, 0


def _darwin_phys_footprint_bytes() -> int:
    """Query current macOS ``phys_footprint`` via Mach ``task_info(TASK_VM_INFO)`` (drops when memory is freed)."""
    try:
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        mach_task_self = libc.mach_task_self
        mach_task_self.restype = ctypes.c_uint32
        task_info = libc.task_info
        task_info.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        task_info.restype = ctypes.c_int

        TASK_VM_INFO = 22
        class _TaskVMInfo(ctypes.Structure):
            _fields_ = [
                ("virtual_size", ctypes.c_uint64),
                ("region_count", ctypes.c_int32),
                ("page_size", ctypes.c_int32),
                ("resident_size", ctypes.c_uint64),
                ("resident_size_peak", ctypes.c_uint64),
                ("device", ctypes.c_uint64),
                ("device_peak", ctypes.c_uint64),
                ("internal", ctypes.c_uint64),
                ("internal_peak", ctypes.c_uint64),
                ("external", ctypes.c_uint64),
                ("external_peak", ctypes.c_uint64),
                ("reusable", ctypes.c_uint64),
                ("reusable_peak", ctypes.c_uint64),
                ("purgeable_volatile_pmap", ctypes.c_uint64),
                ("purgeable_volatile_resident", ctypes.c_uint64),
                ("purgeable_volatile_virtual", ctypes.c_uint64),
                ("compressed", ctypes.c_uint64),
                ("compressed_peak", ctypes.c_uint64),
                ("compressed_lifetime", ctypes.c_uint64),
                ("phys_footprint", ctypes.c_uint64),
            ]

        vm = _TaskVMInfo()
        cnt = ctypes.c_uint32(ctypes.sizeof(vm) // 4)
        if task_info(mach_task_self(), TASK_VM_INFO, ctypes.byref(vm), ctypes.byref(cnt)) == 0:
            if vm.phys_footprint > 0:
                return int(vm.phys_footprint)
            if vm.resident_size > 0:
                return int(vm.resident_size)
    except Exception:
        pass
    return 0


def process_rss_bytes() -> int:
    """Return current process resident/footprint memory in bytes across macOS, Windows & Linux."""
    plat = sys.platform
    try:
        if plat == "linux":
            with open("/proc/self/statm", "r", encoding="ascii") as f:
                parts = f.read().split()
                if len(parts) >= 2:
                    return int(parts[1]) * os.sysconf("SC_PAGE_SIZE")
        elif plat == "win32":
            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            get_proc = ctypes.windll.kernel32.GetCurrentProcess
            get_proc.restype = ctypes.c_void_p
            get_mem = ctypes.windll.psapi.GetProcessMemoryInfo
            get_mem.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            get_mem.restype = ctypes.c_int
            hproc = get_proc()
            if get_mem(hproc, ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize)
        elif plat == "darwin":
            fp = _darwin_phys_footprint_bytes()
            if fp > 0:
                return fp
            import resource
            return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except Exception:
        pass
    return 0


def recommended_undo_memory_mb(total_ram_bytes: int | None = None) -> int:
    """Host-RAM-scaled safe default GUI undo_memory_limit (25% RAM, clamped 1024..8192 MiB)."""
    tot = int(total_ram_bytes) if total_ram_bytes is not None else system_memory_bytes()[0]
    if tot <= 0:
        return 2048
    quarter_mb = int((tot * 0.25) / (1024.0 * 1024.0))
    return max(_UNDO_MEM_MIN_MB, min(_UNDO_MEM_MAX_MB, quarter_mb))


def memory_pressure_snapshot() -> dict:
    """Return live RAM / pressure telemetry and safe non-destructive mitigation advice."""
    tot, avail = system_memory_bytes()
    rss = process_rss_bytes()
    used_pct = round(100.0 * (tot - avail) / float(tot), 1) if tot > 0 else 0.0
    if used_pct >= _PRESSURE_CRIT_PCT:
        level = "CRITICAL"
    elif used_pct >= _PRESSURE_HIGH_PCT:
        level = "HIGH"
    elif used_pct >= _PRESSURE_WARN_PCT:
        level = "ELEVATED"
    else:
        level = "OK"

    recs = []
    if level in {"HIGH", "CRITICAL"}:
        recs.append("Run Heavy-Scene Stabilizer (Takes > Doctor > Stabilize Scene) to cap viewport SubD & textures.")
        recs.append("Save a backup copy and purge unused datablocks.")
    elif level == "ELEVATED":
        recs.append("Enable Cycles .tx texture cache or viewport Simplify before heavy edits.")

    return {
        "platform": platform.system(),
        "total_ram_mb": round(tot / (1024.0 * 1024.0), 1),
        "available_ram_mb": round(avail / (1024.0 * 1024.0), 1),
        "process_rss_mb": round(rss / (1024.0 * 1024.0), 1),
        "used_pct": used_pct,
        "pressure": level,
        "recommended_undo_memory_mb": recommended_undo_memory_mb(tot),
        "recommendations": recs,
    }


def apply_safe_gui_undo_budget(prefs=None, *, undo_memory_mb: int = 0, force: bool = False) -> dict:
    """Replace unlimited GUI ``undo_memory_limit == 0`` with a host-RAM-scaled safety cap once at startup."""
    global _STARTUP_UNDO_APPLIED
    try:
        import bpy
        if prefs is None:
            prefs = getattr(getattr(bpy, "context", None), "preferences", None)
    except Exception:
        pass
    edit = getattr(prefs, "edit", None) if prefs is not None else None
    if edit is None or not hasattr(edit, "undo_memory_limit"):
        return {"applied": False, "reason": "no_preferences"}
    cur = int(getattr(edit, "undo_memory_limit", 0) or 0)
    target = int(undo_memory_mb) if int(undo_memory_mb) > 0 else recommended_undo_memory_mb()
    if force or (cur == 0 and not _STARTUP_UNDO_APPLIED):
        edit.undo_memory_limit = target
        _STARTUP_UNDO_APPLIED = True
        return {"applied": True, "previous_mb": cur, "undo_memory_limit_mb": target}
    return {"applied": False, "previous_mb": cur, "undo_memory_limit_mb": cur}


def soft_reclaim_gui_memory(scene=None) -> dict:
    """Non-destructive GUI memory trim (never kills an unsaved session): Python GC + checkpoint pool trim."""
    reclaimed = []
    gc.collect()
    reclaimed.append("python_gc")
    try:
        from . import scene_checkpoint_ops
        before_n = len(scene_checkpoint_ops._MESH_CO_POOL)
        scene_checkpoint_ops._MESH_CO_POOL.clear()
        if before_n:
            reclaimed.append(f"checkpoint_pool:{before_n}")
    except Exception:
        pass
    if scene is not None and hasattr(scene, "render"):
        try:
            snap = memory_pressure_snapshot()
            if snap["pressure"] == "CRITICAL" and not scene.render.use_simplify:
                scene.render.use_simplify = True
                scene.render.simplify_subdivision = min(int(scene.render.simplify_subdivision), 1)
                reclaimed.append("viewport_simplify_subdiv:1")
        except Exception:
            pass
    return {"reclaimed": reclaimed, "memory": memory_pressure_snapshot()}


def register():
    """Register memory guard without mutating user preferences on startup.

    ``apply_safe_gui_undo_budget()`` is applied explicitly via Heavy-Scene Stabilizer
    so upgrading or launching Angelo never silently rewrites a user's ``userpref.blend``.
    """
    return None


def unregister():
    return None
