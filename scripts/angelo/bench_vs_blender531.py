#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified cross-platform head-to-head benchmark suite: Angelo vs official Blender 5.3.1.

Runs identical scenes, settings, and measurements on macOS (Metal), Linux (OptiX/CUDA/Vulkan),
and Windows (OptiX/CUDA/Vulkan), writing machine-readable JSON plus a concise comparison table.

Usage:
  python3 scripts/angelo/bench_vs_blender531.py \
      --blender /path/to/blender \
      --angelo /path/to/angelo \
      --out /tmp/bench_results.json \
      [--blender-bundle /path/to/Blender.app_or_dir] \
      [--angelo-bundle /path/to/Angelo.app_or_dir] \
      [--blender-archive /path/to/blender.dmg_msi_tarxz] \
      [--angelo-archive /path/to/angelo.dmg_msi_tarxz] \
      [--gpu-backends METAL|OPTIX,CUDA] \
      [--skip-gui] [--skip-eevee]
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def get_dir_sizes(root: Path) -> dict[str, Any]:
    logical = 0
    allocated = 0
    files = 0
    is_win = sys.platform == "win32"
    get_compressed = None
    if is_win:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_compressed = kernel32.GetCompressedFileSizeW
        get_compressed.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
        get_compressed.restype = ctypes.c_uint32

    seen_inodes: set[tuple[int, int]] = set()
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            files += 1
            if not is_win:
                key = (st.st_dev, st.st_ino)
                if key in seen_inodes:
                    continue
                seen_inodes.add(key)
                logical += st.st_size
                allocated += getattr(st, "st_blocks", 0) * 512
            else:
                logical += st.st_size
                high = ctypes.c_uint32(0)
                low = get_compressed(p, ctypes.byref(high))
                if low == 0xFFFFFFFF and ctypes.get_last_error() != 0:
                    allocated += st.st_size
                else:
                    allocated += (high.value << 32) | low
    return {
        "logical_bytes": logical,
        "allocated_bytes": allocated,
        "logical_mib": round(logical / 1048576.0, 2),
        "allocated_mib": round(allocated / 1048576.0, 2),
        "file_count": files,
    }


def query_nvidia_vram_mib() -> float | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        vals = [float(line.strip()) for line in out.splitlines() if line.strip()]
        return max(vals) if vals else None
    except Exception:
        return None


def compute_psnr_from_png(blender_exe: str, img_a: str, img_b: str) -> float | None:
    """Compute RGB PSNR using Blender's bundled Python + bpy.data.images (zero external deps)."""
    code = f"""
import bpy, math, numpy as np
a = bpy.data.images.load({img_a!r})
b = bpy.data.images.load({img_b!r})
pa = np.empty(len(a.pixels), dtype=np.float32)
pb = np.empty(len(b.pixels), dtype=np.float32)
a.pixels.foreach_get(pa)
b.pixels.foreach_get(pb)
pa = pa.reshape(-1, 4)[:, :3]
pb = pb.reshape(-1, 4)[:, :3]
mse = float(np.mean((pa - pb) ** 2))
psnr = 999.0 if mse <= 1e-12 else 10.0 * math.log10(1.0 / mse)
print(f"PSNR_DB={{psnr:.2f}}")
"""
    proc = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("PSNR_DB="):
            return float(line.split("=", 1)[1])
    return None


def bench_warm_startup(exe: str, runs: int = 7) -> dict[str, Any]:
    cmd = [exe, "-b", "--factory-startup", "--python-expr", "import sys"]
    # 1 warmup run
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60)
    samples_ms: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
    return {
        "median_ms": round(statistics.median(samples_ms), 2),
        "min_ms": round(min(samples_ms), 2),
        "max_ms": round(max(samples_ms), 2),
        "samples_ms": [round(x, 2) for x in samples_ms],
    }


BOOT_MEM_SCRIPT = r"""
import ctypes, json, os, sys

def measure_mem():
    out = {}
    if sys.platform == "darwin":
        class TaskVMInfo(ctypes.Structure):
            _fields_ = [
                ("virtual_size", ctypes.c_uint64), ("region_count", ctypes.c_int32), ("page_size", ctypes.c_int32),
                ("resident_size", ctypes.c_uint64), ("resident_size_peak", ctypes.c_uint64),
                ("device", ctypes.c_uint64), ("device_peak", ctypes.c_uint64),
                ("internal", ctypes.c_uint64), ("internal_peak", ctypes.c_uint64),
                ("external", ctypes.c_uint64), ("external_peak", ctypes.c_uint64),
                ("reusable", ctypes.c_uint64), ("reusable_peak", ctypes.c_uint64),
                ("purgeable_volatile_pmap", ctypes.c_uint64), ("purgeable_volatile_resident", ctypes.c_uint64),
                ("purgeable_volatile_virtual", ctypes.c_uint64),
                ("compressed", ctypes.c_uint64), ("compressed_peak", ctypes.c_uint64), ("compressed_lifetime", ctypes.c_uint64),
                ("phys_footprint", ctypes.c_uint64),
            ]
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        libc.mach_task_self.restype = ctypes.c_uint32
        info = TaskVMInfo()
        count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
        libc.task_info(libc.mach_task_self(), 22, ctypes.byref(info), ctypes.byref(count))
        out["phys_footprint_mib"] = round(info.phys_footprint / 1048576.0, 2)
        out["rss_mib"] = round(info.resident_size / 1048576.0, 2)
        # Check loaded dylibs for usd/osl
        import subprocess
        vm = subprocess.check_output(["vmmap", "-summary", str(os.getpid())], text=True, stderr=subprocess.DEVNULL)
        out["usd_loaded"] = "libusd_ms" in vm
        out["osl_loaded"] = "liboslexec" in vm
    elif sys.platform.startswith("linux"):
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["rss_mib"] = round(int(line.split()[1]) / 1024.0, 2)
                elif line.startswith("VmHWM:"):
                    out["hwm_mib"] = round(int(line.split()[1]) / 1024.0, 2)
        maps = open("/proc/self/maps", "r", encoding="utf-8").read()
        out["usd_loaded"] = "libusd_ms" in maps
        out["osl_loaded"] = "liboslexec" in maps
    elif sys.platform == "win32":
        class PMCEx(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]
        psapi = ctypes.WinDLL("psapi")
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        k32.GetModuleHandleW.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        pmc = PMCEx()
        pmc.cb = ctypes.sizeof(pmc)
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        out["rss_mib"] = round(pmc.WorkingSetSize / 1048576.0, 2)
        out["private_mib"] = round(pmc.PrivateUsage / 1048576.0, 2)
        out["usd_loaded"] = bool(k32.GetModuleHandleW("usd_ms.dll"))
        out["osl_loaded"] = bool(k32.GetModuleHandleW("oslexec.dll"))
    return out

print("BOOT_MEM_JSON=" + json.dumps(measure_mem()))
"""


def bench_boot_mem(exe: str) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(BOOT_MEM_SCRIPT)
        script_path = tf.name
    try:
        proc = subprocess.run(
            [exe, "-b", "--factory-startup", "-P", script_path],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("BOOT_MEM_JSON="):
                return json.loads(line.split("=", 1)[1])
        raise RuntimeError(f"BOOT_MEM_JSON missing: {proc.stdout}\n{proc.stderr}")
    finally:
        os.unlink(script_path)


DEPSGRAPH_SCRIPT = r"""
import bpy, json, math, time

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.frame_start = 1
scene.frame_end = 100

for idx in range(30):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=0.4, location=((idx % 6) * 1.4, (idx // 6) * 1.4, 0.0))
    obj = bpy.context.active_object
    mod = obj.modifiers.new("Subsurf", "SUBSURF")
    mod.levels = 1
    mod.render_levels = 1
    disp = obj.modifiers.new("Displace", "DISPLACE")
    disp.strength = 0.25
    obj.location.z = 0.0
    obj.keyframe_insert(data_path="location", frame=1)
    obj.location.z = 2.0 * math.sin(idx + 1.0)
    obj.rotation_euler.z = 3.14159
    obj.keyframe_insert(data_path="location", frame=50)
    obj.keyframe_insert(data_path="rotation_euler", frame=50)
    obj.location.z = 0.0
    obj.rotation_euler.z = 6.28318
    obj.keyframe_insert(data_path="location", frame=100)
    obj.keyframe_insert(data_path="rotation_euler", frame=100)

# Warmup pass
for f in range(1, 101):
    scene.frame_set(f)

runs = []
for _ in range(3):
    t0 = time.perf_counter()
    for f in range(1, 101):
        scene.frame_set(f)
    runs.append((time.perf_counter() - t0) * 1000.0)

med = sorted(runs)[1]
print("DEPSGRAPH_JSON=" + json.dumps({
    "median_ms": round(med, 2),
    "fps": round(100000.0 / med, 1),
    "runs_ms": [round(x, 2) for x in runs],
}))
"""


def bench_depsgraph(exe: str) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(DEPSGRAPH_SCRIPT)
        script_path = tf.name
    try:
        proc = subprocess.run(
            [exe, "-b", "--factory-startup", "-P", script_path],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("DEPSGRAPH_JSON="):
                return json.loads(line.split("=", 1)[1])
        raise RuntimeError(f"DEPSGRAPH_JSON missing: {proc.stdout}\n{proc.stderr}")
    finally:
        os.unlink(script_path)


CYCLES_SCRIPT = r"""
import bpy, json, os, time

device_type = os.environ["BENCH_DEV"]
scene_kind = os.environ["BENCH_SCENE"]
use_oidn = os.environ["BENCH_OIDN"] == "1"
samples = int(os.environ.get("BENCH_SPP", "64"))
out_png = os.environ["BENCH_OUT_PNG"]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "GPU"
scene.cycles.samples = samples
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.01
scene.cycles.use_denoising = use_oidn
if use_oidn:
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    scene.cycles.denoising_use_gpu = True
scene.render.resolution_x = 1280
scene.render.resolution_y = 720
scene.render.resolution_percentage = 100
scene.render.filepath = out_png

prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = device_type
prefs.refresh_devices()
found = 0
for d in prefs.devices:
    d.use = (d.type == device_type)
    if d.use:
        found += 1
if found == 0:
    raise RuntimeError(f"No Cycles device of type {device_type}")

world = bpy.data.worlds.new("W")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.04, 0.05, 0.08, 1.0)

bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -1))
floor = bpy.context.active_object
mf = bpy.data.materials.new("Floor")
mf.use_nodes = True
bsdf_f = mf.node_tree.nodes["Principled BSDF"]
bsdf_f.inputs["Roughness"].default_value = 0.25
bsdf_f.inputs["Metallic"].default_value = 0.1
floor.data.materials.append(mf)

if scene_kind == "light":
    bpy.ops.mesh.primitive_monkey_add(size=2.2, location=(0, 0, 0.3))
    su = bpy.context.active_object
    bpy.ops.object.shade_smooth()
    mod = su.modifiers.new("Subsurf", "SUBSURF")
    mod.levels = 2
    mod.render_levels = 2
    m = bpy.data.materials.new("MatSu")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.8, 0.25, 0.15, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.4
    bsdf.inputs["Roughness"].default_value = 0.2
    su.data.materials.append(m)
    lights = [((4, -4, 5), (0.8, 0.0, 0.7), 500)]
    cam_loc, cam_rot = (0, -6.0, 2.2), (1.25, 0, 0)
else:
    for i in range(7):
        for j in range(7):
            bpy.ops.mesh.primitive_uv_sphere_add(
                segments=48, ring_count=24, radius=0.42,
                location=((i - 3) * 1.1, (j - 3) * 1.1, 0),
            )
            o = bpy.context.active_object
            bpy.ops.object.shade_smooth()
            m = bpy.data.materials.new(f"M_{i}_{j}")
            m.use_nodes = True
            nt = m.node_tree
            bsdf = nt.nodes["Principled BSDF"]
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 6.0 + (i + j) * 0.5
            nt.links.new(noise.outputs["Fac"], bsdf.inputs["Roughness"])
            bsdf.inputs["Base Color"].default_value = ((i + 1) / 8.0, (j + 1) / 8.0, 0.5, 1.0)
            bsdf.inputs["Metallic"].default_value = 0.8 if (i + j) % 2 == 0 else 0.05
            if (i + j) % 5 == 0:
                bsdf.inputs["Transmission Weight"].default_value = 0.85
                bsdf.inputs["Roughness"].default_value = 0.05
            o.data.materials.append(m)
    lights = [
        ((5, -5, 6), (0.8, 0.0, 0.7), 600),
        ((-6, -4, 5), (0.9, 0.0, -0.8), 450),
        ((0, 6, 7), (-0.7, 0.0, 0.0), 350),
    ]
    cam_loc, cam_rot = (0, -9.5, 5.5), (1.05, 0, 0)

for idx, (loc, rot, energy) in enumerate(lights):
    ld = bpy.data.lights.new(f"L{idx}", "AREA")
    ld.energy = energy
    ld.size = 3.0
    lo = bpy.data.objects.new(f"L{idx}", ld)
    lo.location = loc
    lo.rotation_euler = rot
    scene.collection.objects.link(lo)

cd = bpy.data.cameras.new("Cam")
co = bpy.data.objects.new("Cam", cd)
co.location = cam_loc
co.rotation_euler = cam_rot
scene.collection.objects.link(co)
scene.camera = co

t0 = time.perf_counter()
bpy.ops.render.render(write_still=True)
dt = time.perf_counter() - t0
print("CYCLES_JSON=" + json.dumps({"wall_s": round(dt, 4)}))
"""


def bench_cycles_case(
    exe: str,
    device_type: str,
    scene_kind: str,
    use_oidn: bool,
    out_png: str,
    runs: int = 3,
) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(CYCLES_SCRIPT)
        script_path = tf.name
    try:
        # Warmup kernel / OptiX cache (8 spp)
        env = dict(os.environ)
        env.update(
            {
                "BENCH_DEV": device_type,
                "BENCH_SCENE": scene_kind,
                "BENCH_OIDN": "1" if use_oidn else "0",
                "BENCH_SPP": "8",
                "BENCH_OUT_PNG": out_png,
            }
        )
        subprocess.run(
            [exe, "-b", "--factory-startup", "-P", script_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=240,
        )

        env["BENCH_SPP"] = "64"
        walls: list[float] = []
        pt_times: list[float] = []
        peak_vrams: list[float] = []
        for _ in range(runs):
            proc = subprocess.run(
                [exe, "-b", "--factory-startup", "-P", script_path, "--", "--cycles-print-stats"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
                timeout=300,
            )
            combined = proc.stdout + "\n" + proc.stderr
            wall = None
            for line in combined.splitlines():
                if line.startswith("CYCLES_JSON="):
                    wall = json.loads(line.split("=", 1)[1])["wall_s"]
            m_pt = re.search(r"Path tracing work:\s*\n\s*Total time:\s*([0-9.]+)s", combined)
            if m_pt:
                pt_times.append(float(m_pt.group(1)))
            m_mem = re.search(r"Peak\s+([0-9.]+)M", combined)
            if m_mem:
                peak_vrams.append(float(m_mem.group(1)))
            if wall is None:
                raise RuntimeError(f"CYCLES_JSON missing:\n{combined[-1500:]}")
            walls.append(wall)
        res: dict[str, Any] = {
            "wall_s": round(statistics.median(walls), 4),
            "runs_s": [round(x, 4) for x in walls],
        }
        if pt_times:
            res["path_trace_s"] = round(statistics.median(pt_times), 4)
        if peak_vrams:
            res["cycles_peak_mem_mib"] = round(statistics.median(peak_vrams), 2)
        return res
    finally:
        os.unlink(script_path)


EEVEE_SCRIPT = r"""
import bpy, json, os, time

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.eevee.taa_render_samples = 64
scene.render.resolution_x = 1920
scene.render.resolution_y = 1080
scene.render.resolution_percentage = 100
scene.render.filepath = os.environ["BENCH_OUT_PNG"]

world = bpy.data.worlds.new("W")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.06, 0.1, 1.0)

bpy.ops.mesh.primitive_plane_add(size=18, location=(0, 0, -1))
for i in range(5):
    for j in range(5):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.4, location=((i - 2) * 1.2, (j - 2) * 1.2, 0))
        o = bpy.context.active_object
        bpy.ops.object.shade_smooth()
        m = bpy.data.materials.new(f"EM_{i}_{j}")
        m.use_nodes = True
        bsdf = m.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = ((i + 1) / 6.0, (j + 1) / 6.0, 0.6, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.15 + 0.15 * ((i + j) % 4)
        bsdf.inputs["Metallic"].default_value = 0.7 if (i + j) % 2 == 0 else 0.1
        o.data.materials.append(m)

ld = bpy.data.lights.new("Sun", "SUN")
ld.energy = 3.0
lo = bpy.data.objects.new("Sun", ld)
lo.rotation_euler = (0.7, 0.3, 0.4)
scene.collection.objects.link(lo)

cd = bpy.data.cameras.new("Cam")
co = bpy.data.objects.new("Cam", cd)
co.location = (0, -7.5, 4.2)
co.rotation_euler = (1.05, 0, 0)
scene.collection.objects.link(co)
scene.camera = co

# 1 warmup frame
bpy.ops.render.render(write_still=False)

t0 = time.perf_counter()
for f in range(5):
    co.location.x = (f - 2) * 0.25
    bpy.ops.render.render(write_still=(f == 4))
dt = time.perf_counter() - t0
print("EEVEE_JSON=" + json.dumps({"five_frames_s": round(dt, 4)}))
"""


def bench_eevee(exe: str, out_png: str) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(EEVEE_SCRIPT)
        script_path = tf.name
    try:
        env = dict(os.environ, BENCH_OUT_PNG=out_png)
        t0 = time.perf_counter()
        proc = subprocess.run(
            [exe, "-b", "--factory-startup", "-P", script_path],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=180,
        )
        wall = time.perf_counter() - t0
        for line in proc.stdout.splitlines():
            if line.startswith("EEVEE_JSON="):
                d = json.loads(line.split("=", 1)[1])
                d["wall_s"] = round(wall, 4)
                return d
        raise RuntimeError(f"EEVEE_JSON missing:\n{proc.stdout}\n{proc.stderr}")
    finally:
        os.unlink(script_path)


UNDO_SCRIPT = r"""
import bpy, ctypes, json, numpy as np, os, sys, time

def mem_mib():
    if sys.platform == "darwin":
        class TaskVMInfo(ctypes.Structure):
            _fields_ = [
                ("virtual_size", ctypes.c_uint64), ("region_count", ctypes.c_int32), ("page_size", ctypes.c_int32),
                ("resident_size", ctypes.c_uint64), ("resident_size_peak", ctypes.c_uint64),
                ("device", ctypes.c_uint64), ("device_peak", ctypes.c_uint64),
                ("internal", ctypes.c_uint64), ("internal_peak", ctypes.c_uint64),
                ("external", ctypes.c_uint64), ("external_peak", ctypes.c_uint64),
                ("reusable", ctypes.c_uint64), ("reusable_peak", ctypes.c_uint64),
                ("purgeable_volatile_pmap", ctypes.c_uint64), ("purgeable_volatile_resident", ctypes.c_uint64),
                ("purgeable_volatile_virtual", ctypes.c_uint64),
                ("compressed", ctypes.c_uint64), ("compressed_peak", ctypes.c_uint64), ("compressed_lifetime", ctypes.c_uint64),
                ("phys_footprint", ctypes.c_uint64),
            ]
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        libc.mach_task_self.restype = ctypes.c_uint32
        info = TaskVMInfo()
        count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
        libc.task_info(libc.mach_task_self(), 22, ctypes.byref(info), ctypes.byref(count))
        return info.phys_footprint / 1048576.0
    if sys.platform.startswith("linux"):
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    if sys.platform == "win32":
        class PMCEx(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]
        psapi = ctypes.WinDLL("psapi")
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        pmc = PMCEx()
        pmc.cb = ctypes.sizeof(pmc)
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.PrivateUsage / 1048576.0
    return 0.0

def run_undo():
    try:
        ctx = (
            bpy.context.temp_override(window=bpy.context.window_manager.windows[0])
            if (not bpy.app.background and bpy.context.window_manager.windows)
            else None
        )
        if ctx is not None:
            ctx.__enter__()
        try:
            bpy.context.preferences.edit.use_global_undo = True
            bpy.context.preferences.edit.undo_steps = 64
            bpy.context.preferences.edit.undo_memory_limit = 0
            bpy.ops.object.select_all(action="SELECT")
            bpy.ops.object.delete()
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=510, y_subdivisions=510, size=4.0)
            obj = bpy.context.active_object
            obj_name = obj.name
            n = len(obj.data.vertices)
            obj.shape_key_add(name="Basis", from_mix=False)
            sk = obj.shape_key_add(name="Wave", from_mix=False)
            arr = np.empty(n * 3, dtype=np.float32)
            sk.data.foreach_get("co", arr)
            xs = arr[0::3].copy()
            ys = arr[1::3].copy()
            bpy.ops.ed.undo_push(message="init")

            def parse_stat_mib():
                import re
                s = bpy.context.scene.statistics(bpy.context.view_layer)
                m = re.search(r"Memory:\s*([0-9.]+)\s*(KiB|MiB|GiB)", s)
                if not m:
                    return None
                v, u = float(m.group(1)), m.group(2)
                return round(v * {"KiB": 1 / 1024.0, "MiB": 1.0, "GiB": 1024.0}[u], 2)

            b0 = parse_stat_mib()
            m0 = mem_mib()
            t0 = time.perf_counter()
            for step in range(40):
                arr[2::3] = 0.05 * np.cos(xs * 6.0 + step * 0.3) * np.cos(ys * 6.0)
                sk.data.foreach_set("co", arr)
                bpy.ops.ed.undo_push(message=f"wave_{step}")
            dt = time.perf_counter() - t0
            b1 = parse_stat_mib()
            m1 = mem_mib()
            z_after = float(sk.data[0].co.z)
            bpy.ops.ed.undo()
            sk_prev = bpy.data.objects[obj_name].data.shape_keys.key_blocks["Wave"]
            z_prev = float(sk_prev.data[0].co.z)
            print("UNDO_JSON=" + json.dumps({
                "verts": n,
                "steps": 40,
                "push_s": round(dt, 3),
                "blender_mem_before_mib": b0,
                "blender_mem_after_mib": b1,
                "blender_delta_mib": round(b1 - b0, 2) if (b0 is not None and b1 is not None) else None,
                "mem_before_mib": round(m0, 2),
                "mem_after_mib": round(m1, 2),
                "delta_mib": round(m1 - m0, 2),
                "reverted": abs(z_after - z_prev) > 1e-6,
            }), flush=True)
        finally:
            if ctx is not None:
                ctx.__exit__(None, None, None)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print("UNDO_ERR=" + repr(exc), flush=True)
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return None

if bpy.app.background:
    run_undo()
else:
    bpy.app.timers.register(run_undo, first_interval=1.0)
"""


def bench_undo(exe: str, gui: bool) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(UNDO_SCRIPT)
        script_path = tf.name
    try:
        cmd = [exe, "--factory-startup"]
        if not gui:
            cmd.append("-b")
        else:
            cmd.extend(["--window-geometry", "0", "0", "800", "600"])
        cmd.extend(["-P", script_path])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=180)
        for line in proc.stdout.splitlines():
            if line.startswith("UNDO_JSON="):
                return json.loads(line.split("=", 1)[1])
        raise RuntimeError(f"UNDO_JSON missing:\n{proc.stdout}\n{proc.stderr}")
    finally:
        os.unlink(script_path)


GUI_MEM_SCRIPT = r"""
import bpy, ctypes, json, os, re, subprocess, sys, time

mode = os.environ.get("BENCH_SHADING", "SOLID")
t_start = float(os.environ["BENCH_T0"])
state = {"done": False}

def measure():
    out = {"ready_s": round(time.perf_counter() - t_start, 3), "shading": mode}
    if sys.platform == "darwin":
        vm = subprocess.check_output(["vmmap", "-summary", str(os.getpid())], text=True, stderr=subprocess.DEVNULL)
        m_fp = re.search(r"Physical footprint:\s+([0-9.]+)([KMG])", vm)
        if m_fp:
            val, unit = float(m_fp.group(1)), m_fp.group(2)
            mult = {"K": 1 / 1024.0, "M": 1.0, "G": 1024.0}[unit]
            out["phys_footprint_mib"] = round(val * mult, 2)
        m_io = re.search(r"IOAccelerator \(graphics\)\s+\S+\s+\S+\s+([0-9.]+)([KMG])", vm)
        if m_io:
            val, unit = float(m_io.group(1)), m_io.group(2)
            mult = {"K": 1 / 1024.0, "M": 1.0, "G": 1024.0}[unit]
            out["ioaccel_dirty_mib"] = round(val * mult, 2)
        m_ios = re.search(r"IOSurface\s+\S+\s+\S+\s+([0-9.]+)([KMG])", vm)
        if m_ios:
            val, unit = float(m_ios.group(1)), m_ios.group(2)
            mult = {"K": 1 / 1024.0, "M": 1.0, "G": 1024.0}[unit]
            out["iosurface_dirty_mib"] = round(val * mult, 2)
    elif sys.platform.startswith("linux"):
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["rss_mib"] = round(int(line.split()[1]) / 1024.0, 2)
    elif sys.platform == "win32":
        class PMCEx(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]
        psapi = ctypes.WinDLL("psapi")
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        pmc = PMCEx()
        pmc.cb = ctypes.sizeof(pmc)
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        out["rss_mib"] = round(pmc.WorkingSetSize / 1048576.0, 2)
        out["private_mib"] = round(pmc.PrivateUsage / 1048576.0, 2)
    print("GUI_MEM_JSON=" + json.dumps(out), flush=True)
    sys.stdout.flush()
    os._exit(0)
    return None

def switch_shading():
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            for sp in area.spaces:
                if sp.type == "VIEW_3D":
                    sp.shading.type = mode
    bpy.app.timers.register(measure, first_interval=6.5)
    return None

bpy.app.timers.register(switch_shading, first_interval=0.5)
"""


def bench_gui_mem(exe: str, shading: str = "SOLID") -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(GUI_MEM_SCRIPT)
        script_path = tf.name
    try:
        env = dict(os.environ, BENCH_SHADING=shading, BENCH_T0=str(time.perf_counter()))
        proc = subprocess.run(
            [exe, "--factory-startup", "--window-geometry", "0", "0", "2560", "1440", "-P", script_path],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("GUI_MEM_JSON="):
                return json.loads(line.split("=", 1)[1])
        raise RuntimeError(f"GUI_MEM_JSON missing:\n{proc.stdout}\n{proc.stderr}")
    finally:
        os.unlink(script_path)


MULTIVIEW_SCRIPT = r"""
import bpy, json, math, os, statistics, sys, tempfile, time
import numpy as np

engine = os.environ["MV_ENGINE"]
dev = os.environ.get("MV_DEV", "")
objects_n = int(os.environ.get("MV_OBJECTS", "16"))
render_levels = int(os.environ.get("MV_SUBSURF", "2"))
res = int(os.environ.get("MV_RES", "512"))
samples = int(os.environ.get("MV_SAMPLES", "16"))
out_png = os.environ["MV_OUT_PNG"]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = engine
scene.render.resolution_x = res
scene.render.resolution_y = res
scene.render.resolution_percentage = 100
scene.render.dither_intensity = 0.0
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.render.image_settings.color_depth = "8"
scene.render.image_settings.compression = 0
scene.view_settings.view_transform = "Standard"
scene.view_settings.look = "None"
scene.view_settings.exposure = 0.0

if engine == "BLENDER_EEVEE":
    scene.eevee.taa_render_samples = samples
elif engine == "BLENDER_WORKBENCH":
    scene.display.render_aa = str(samples) if str(samples) in {"OFF", "FXAA", "5", "8", "11", "16", "32"} else "8"
elif engine == "CYCLES":
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = dev
    prefs.refresh_devices()
    for d in prefs.devices:
        d.use = (d.type == dev)
    scene.cycles.device = "GPU"
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False

world = bpy.data.worlds.new("MVWorld")
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs["Color"].default_value = (0.08, 0.12, 0.22, 1.0)
    bg.inputs["Strength"].default_value = 1.0
scene.world = world

cam_data = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam

light_data = bpy.data.lights.new("Key", "AREA")
light_data.energy = 260.0
light_data.size = 2.5
light = bpy.data.objects.new("Key", light_data)
scene.collection.objects.link(light)
light.location = (3.5, -4.0, 5.0)
light.rotation_euler = (0.65, 0.1, 0.6)

cols = max(1, int(math.ceil(math.sqrt(objects_n))))
for idx in range(objects_n):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=0.95)
    ob = bpy.context.active_object
    r = idx // cols
    c = idx % cols
    ob.location = ((c - (cols - 1) * 0.5) * 2.1, (r - (cols - 1) * 0.5) * 2.1, 0.0)
    ob.color = (0.2 + 0.15 * (idx % 5), 0.35 + 0.1 * (idx % 4), 0.85 - 0.12 * (idx % 5), 1.0)
    if render_levels > 0:
        sub = ob.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = 0
        sub.render_levels = render_levels
    mat = bpy.data.materials.new(f"Mat_{idx}")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (
        0.15 + 0.2 * (idx % 4),
        0.25 + 0.18 * ((idx + 1) % 4),
        0.30 + 0.15 * ((idx + 2) % 4),
        1.0,
    )
    bsdf.inputs["Roughness"].default_value = 0.28 + 0.1 * (idx % 3)
    ob.data.materials.append(mat)

bpy.context.view_layer.update()

import _bpy
jobs = getattr(_bpy, "_angelo_jobs", None)
has_persist = jobs is not None and hasattr(jobs, "look_persistent_arm")

angles = [
    ((0.0, -9.5, 3.6), (1.22, 0.0, 0.0)),
    ((2.8, -9.0, 3.8), (1.20, 0.0, 0.30)),
    ((-2.8, -9.0, 3.8), (1.20, 0.0, -0.30)),
    ((0.0, -8.5, 4.4), (1.12, 0.0, 0.0)),
]

times = []
try:
    for i, (loc, rot) in enumerate(angles):
        cam.location = loc
        cam.rotation_euler = rot
        scene.render.filepath = out_png if i == len(angles) - 1 else (out_png + f".{i}.png")
        if has_persist:
            jobs.look_persistent_arm(scene, True)
        t0 = time.perf_counter()
        try:
            bpy.ops.render.render(write_still=True)
        finally:
            if has_persist:
                jobs.look_persistent_arm(scene, False)
        times.append(time.perf_counter() - t0)
finally:
    if has_persist:
        jobs.look_persistent_release(scene)

print("MULTIVIEW_JSON=" + json.dumps({
    "engine": engine,
    "dev": dev,
    "objects": objects_n,
    "render_levels": render_levels,
    "samples": samples,
    "has_persistent_engine": has_persist,
    "first_view_s": round(times[0], 4),
    "subsequent_s": [round(x, 4) for x in times[1:]],
    "median_subsequent_s": round(statistics.median(times[1:]), 4),
}), flush=True)
"""


def bench_multiview(exe: str, engine: str, dev: str, objects_n: int, subsurf: int, samples: int, out_png: str) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(MULTIVIEW_SCRIPT)
        script_path = tf.name
    try:
        env = dict(
            os.environ,
            MV_ENGINE=engine,
            MV_DEV=dev,
            MV_OBJECTS=str(objects_n),
            MV_SUBSURF=str(subsurf),
            MV_RES="512",
            MV_SAMPLES=str(samples),
            MV_OUT_PNG=out_png,
        )
        proc = subprocess.run(
            [exe, "--factory-startup", "-b", "-P", script_path],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("MULTIVIEW_JSON="):
                return json.loads(line.split("=", 1)[1])
        raise RuntimeError(f"MULTIVIEW_JSON missing:\n{proc.stdout}\n{proc.stderr}")
    finally:
        os.unlink(script_path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--blender", required=True)
    ap.add_argument("--angelo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--blender-bundle", default="")
    ap.add_argument("--angelo-bundle", default="")
    ap.add_argument("--blender-archive", default="")
    ap.add_argument("--angelo-archive", default="")
    ap.add_argument("--gpu-backends", default="METAL" if sys.platform == "darwin" else "OPTIX,CUDA")
    ap.add_argument("--skip-gui", action="store_true")
    ap.add_argument("--skip-eevee", action="store_true")
    args = ap.parse_args()

    results: dict[str, Any] = {
        "platform": sys.platform,
        "machine": platform.machine(),
        "os_release": platform.platform(),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "blender_exe": args.blender,
        "angelo_exe": args.angelo,
        "metrics": {},
    }

    if args.blender_bundle and args.angelo_bundle:
        results["metrics"]["installed_size"] = {
            "blender": get_dir_sizes(Path(args.blender_bundle)),
            "angelo": get_dir_sizes(Path(args.angelo_bundle)),
        }
    if args.blender_archive and args.angelo_archive:
        results["metrics"]["archive_size"] = {
            "blender_mib": round(os.path.getsize(args.blender_archive) / 1048576.0, 2),
            "angelo_mib": round(os.path.getsize(args.angelo_archive) / 1048576.0, 2),
        }

    print("-> Warm startup (-b)...", flush=True)
    results["metrics"]["warm_startup"] = {
        "blender": bench_warm_startup(args.blender),
        "angelo": bench_warm_startup(args.angelo),
    }

    print("-> Boot memory (-b)...", flush=True)
    results["metrics"]["boot_memory"] = {
        "blender": bench_boot_mem(args.blender),
        "angelo": bench_boot_mem(args.angelo),
    }

    print("-> CPU Depsgraph 100F...", flush=True)
    results["metrics"]["depsgraph_100f"] = {
        "blender": bench_depsgraph(args.blender),
        "angelo": bench_depsgraph(args.angelo),
    }

    backends = [b.strip() for b in args.gpu_backends.split(",") if b.strip()]
    cycles_out: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        for dev in backends:
            for scene_kind in ("light", "heavy"):
                for use_oidn in (False, True):
                    key = f"{dev}_{scene_kind}_{'oidn' if use_oidn else 'raw'}"
                    print(f"-> Cycles {key}...", flush=True)
                    png_b = os.path.join(td, f"b_{key}.png")
                    png_a = os.path.join(td, f"a_{key}.png")
                    res_b = bench_cycles_case(args.blender, dev, scene_kind, use_oidn, png_b)
                    res_a = bench_cycles_case(args.angelo, dev, scene_kind, use_oidn, png_a)
                    psnr = compute_psnr_from_png(args.blender, png_b, png_a)
                    speedup = round(res_b["wall_s"] / res_a["wall_s"], 3) if res_a["wall_s"] > 0 else 0.0
                    cycles_out[key] = {
                        "blender": res_b,
                        "angelo": res_a,
                        "speedup_x": speedup,
                        "psnr_db": psnr,
                    }
        results["metrics"]["cycles"] = cycles_out

        if not args.skip_eevee:
            print("-> EEVEE 1080p 64spp 5 frames...", flush=True)
            png_b = os.path.join(td, "b_eevee.png")
            png_a = os.path.join(td, "a_eevee.png")
            eb = bench_eevee(args.blender, png_b)
            ea = bench_eevee(args.angelo, png_a)
            psnr = compute_psnr_from_png(args.blender, png_b, png_a)
            results["metrics"]["eevee_1080p_5f"] = {
                "blender": eb,
                "angelo": ea,
                "speedup_x": round(eb["five_frames_s"] / ea["five_frames_s"], 3),
                "psnr_db": psnr,
            }

        mv_out: dict[str, Any] = {}
        mv_cases = []
        if not args.skip_eevee:
            mv_cases.append(("eevee_16subsurf", "BLENDER_EEVEE", "", 16, 2, 16))
            mv_cases.append(("workbench_4subsurf", "BLENDER_WORKBENCH", "", 4, 2, 8))
        for dev in backends:
            mv_cases.append((f"cycles_{dev.lower()}_16subsurf", "CYCLES", dev, 16, 2, 16))
        for key, eng, dev, objs_n, sub_l, spp in mv_cases:
            print(f"-> Multi-view persistent look {key}...", flush=True)
            pb = os.path.join(td, f"mv_b_{key}.png")
            pa = os.path.join(td, f"mv_a_{key}.png")
            mb = bench_multiview(args.blender, eng, dev, objs_n, sub_l, spp, pb)
            ma = bench_multiview(args.angelo, eng, dev, objs_n, sub_l, spp, pa)
            psnr = compute_psnr_from_png(args.blender, pb, pa)
            mv_out[key] = {
                "blender": mb,
                "angelo": ma,
                "speedup_x": round(mb["median_subsequent_s"] / max(1e-6, ma["median_subsequent_s"]), 2),
                "psnr_db": psnr,
            }
        results["metrics"]["multiview_look"] = mv_out

    if not args.skip_gui:
        print("-> GUI 1440p SOLID memory...", flush=True)
        results["metrics"]["gui_1440p_solid"] = {
            "blender": bench_gui_mem(args.blender, "SOLID"),
            "angelo": bench_gui_mem(args.angelo, "SOLID"),
        }
        print("-> GUI 20-step shape-key Undo memory...", flush=True)
        results["metrics"]["gui_undo_20steps"] = {
            "blender": bench_undo(args.blender, gui=True),
            "angelo": bench_undo(args.angelo, gui=True),
        }
    else:
        print("-> Headless 20-step shape-key Undo memory...", flush=True)
        results["metrics"]["undo_20steps"] = {
            "blender": bench_undo(args.blender, gui=False),
            "angelo": bench_undo(args.angelo, gui=False),
        }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {out_path}")
    print(json.dumps(results["metrics"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
