# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes bridge to Angelo's native Metal / CUDA / C++17 GPU simulation library (bf_intern_angelo_gpu_sim).

Accelerates sparse 3D smoke/fire Navier-Stokes, incompressible PBF/SPH liquid, hydraulic/thermal
terrain erosion, and seamless 4D-torus procedural PBR textures with graceful NumPy fallback.
"""

import ctypes
import math
import os
import sys
from pathlib import Path

import numpy as np

BACKEND_CODES = {"AUTO": 0, "METAL": 1, "CUDA": 2, "CPU": 3, "HIP": 4, "ONEAPI": 5}
BACKEND_NAMES = {0: "AUTO", 1: "METAL", 2: "CUDA", 3: "CPU", 4: "HIP", 5: "ONEAPI"}
PATTERN_CODES = {
    "BRICK_MORTAR": 0,
    "FABRIC_WEAVE": 1,
    "WOOD_GRAIN": 2,
    "HEX_SCALES": 3,
    "COBBLESTONE": 4,
    "PERLIN_ROCK": 5,
}

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)


class _BackendInfoC(ctypes.Structure):
    _fields_ = [
        ("has_metal", ctypes.c_int32),
        ("has_cuda", ctypes.c_int32),
        ("recommended_backend", ctypes.c_int32),
        ("cpu_cores", ctypes.c_int32),
        ("max_threads_per_group", ctypes.c_int32),
        ("device_name", ctypes.c_char * 128),
    ]


class _SmokeDescC(ctypes.Structure):
    _fields_ = [
        ("grid_res", ctypes.c_int32),
        ("frames", ctypes.c_int32),
        ("is_fire", ctypes.c_int32),
        ("jacobi_iters_a", ctypes.c_int32),
        ("jacobi_iters_b", ctypes.c_int32),
        ("domain_size_m", ctypes.c_float),
        ("dt", ctypes.c_float),
        ("buoyancy", ctypes.c_float),
        ("vorticity", ctypes.c_float),
        ("cooling_rate", ctypes.c_float),
        ("fuel_rate", ctypes.c_float),
        ("emitter_pos", ctypes.c_float * 3),
        ("emitter_radius", ctypes.c_float),
    ]


class _LiquidDescC(ctypes.Structure):
    _fields_ = [
        ("particle_count", ctypes.c_int32),
        ("frames", ctypes.c_int32),
        ("substeps", ctypes.c_int32),
        ("pbf_iters", ctypes.c_int32),
        ("dt", ctypes.c_float),
        ("h", ctypes.c_float),
        ("rest_density", ctypes.c_float),
        ("mass", ctypes.c_float),
        ("viscosity", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("domain_max", ctypes.c_float * 3),
        ("margin", ctypes.c_float * 3),
    ]


class _ErosionDescC(ctypes.Structure):
    _fields_ = [
        ("grid_res", ctypes.c_int32),
        ("hydraulic_steps", ctypes.c_int32),
        ("thermal_steps", ctypes.c_int32),
        ("cell_m", ctypes.c_float),
        ("dt", ctypes.c_float),
        ("rain_rate", ctypes.c_float),
        ("evaporation", ctypes.c_float),
        ("talus_angle_deg", ctypes.c_float),
        ("ks", ctypes.c_float),
        ("kd", ctypes.c_float),
        ("kc", ctypes.c_float),
    ]


class _ProcTexDescC(ctypes.Structure):
    _fields_ = [
        ("pattern_id", ctypes.c_int32),
        ("resolution", ctypes.c_int32),
        ("seed", ctypes.c_int32),
        ("voronoi_count", ctypes.c_int32),
        ("scale", ctypes.c_float),
        ("detail", ctypes.c_float),
        ("voronoi_pts", _c_f32_p),
    ]


_LIB_CACHE = None
_LIB_TRIED = False
_LIB_PATH = ""
_LIB_LOAD_ERROR = ""
_LAST_FALLBACK_REASON = ""
_HAS_GPU = False


def last_fallback_reason():
    """Return the latest GPU->CPU or native->NumPy fallback diagnostic reason (empty if none)."""
    return _LAST_FALLBACK_REASON


def _record_fallback(op_name, requested, *, actual=None, rc=None):
    global _LAST_FALLBACK_REASON
    req = str(requested or "AUTO").upper()
    if actual is None:
        if rc is None:
            _LAST_FALLBACK_REASON = f"{op_name}:native_library_unavailable:{_LIB_LOAD_ERROR or 'library_not_found'}"
        else:
            _LAST_FALLBACK_REASON = f"{op_name}:native_{req.lower()}_failed_rc_{int(rc)}:fallback_to_numpy"
        return
    if req in {"METAL", "CUDA", "HIP", "ONEAPI"} and actual != req:
        _LAST_FALLBACK_REASON = f"{op_name}:requested_{req}_fallback_to_{actual}"
    elif req == "AUTO" and actual == "CPU" and _HAS_GPU:
        _LAST_FALLBACK_REASON = f"{op_name}:auto_gpu_fallback_to_cpu"
    else:
        _LAST_FALLBACK_REASON = ""


def _library_filename():
    if sys.platform == "darwin":
        return "libbf_intern_angelo_gpu_sim.dylib"
    if sys.platform == "win32":
        return "bf_intern_angelo_gpu_sim.dll"
    return "libbf_intern_angelo_gpu_sim.so"


def _is_script_confined(err):
    try:
        from . import script_confinement
        return isinstance(err, script_confinement.ScriptConfined)
    except Exception:
        return type(err).__name__ == "ScriptConfined"


def _is_release_install():
    """Return True when running inside a packaged release bundle (has agent-runtime-release.json)."""
    exe_dir = Path(sys.executable).resolve().parent
    markers = [
        exe_dir / "agent-runtime-release.json",
        exe_dir.parent / "Resources" / "agent-runtime-release.json",
        exe_dir.parent / "agent-runtime-release.json",
    ]
    try:
        import bpy
        for scope in ("SYSTEM", "LOCAL"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                markers.extend([p / "agent-runtime-release.json", p.parent / "agent-runtime-release.json"])
    except ImportError:
        pass
    return any(m.is_file() for m in markers)


def find_gpu_sim_library():
    """Locate ``bf_intern_angelo_gpu_sim`` strictly inside install/bundle layouts (no parent-dir walk)."""
    fname = _library_filename()
    here = Path(__file__).resolve().parent
    candidates = [here / fname, here / "native" / fname]
    try:
        import bpy
        for scope in ("SYSTEM_LIBS", "LOCAL", "SYSTEM"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                candidates.extend([
                    p / fname, p / "lib" / fname, p / "blender.shared" / fname,
                    p / "scripts" / "addons_core" / "angelo_agent" / fname,
                    p.parent / "lib" / fname, p.parent / "blender.shared" / fname,
                    p.parent / "Resources" / "lib" / fname,
                ])
        binary_path = getattr(bpy.app, "binary_path", "")
        if binary_path:
            bin_dir = Path(binary_path).resolve().parent
            candidates.extend([
                bin_dir / fname, bin_dir / "lib" / fname, bin_dir / "blender.shared" / fname,
                bin_dir.parent / "Resources" / "lib" / fname,
            ])
    except ImportError:
        pass

    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / fname, exe_dir / "lib" / fname, exe_dir / "blender.shared" / fname,
        exe_dir.parent / "Resources" / "lib" / fname, exe_dir.parent / "lib" / fname,
        exe_dir.parent / "blender.shared" / fname,
    ])
    # Bundled Python layouts: <app>/Contents/Resources/<ver>/python/bin/python3.x (macOS) or
    # <app>/<ver>/python/bin/python3.x (Linux/Windows).
    for up in (2, 3):
        if len(exe_dir.parents) > up:
            anc = exe_dir.parents[up]
            candidates.extend([
                anc / fname, anc / "lib" / fname, anc / "blender.shared" / fname,
                anc / "Resources" / "lib" / fname,
            ])
    if not _is_release_install():
        env_p = os.environ.get("ANGELO_GPU_SIM_LIB", "").strip()
        if env_p and Path(env_p).is_file():
            return Path(env_p)
    seen = set()
    for cand in candidates:
        key = str(cand)
        if key not in seen:
            seen.add(key)
            if cand.is_file():
                return cand
    return None


def _load_library():
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_LOAD_ERROR, _HAS_GPU
    if _LIB_TRIED:
        return _LIB_CACHE
    try:
        path = find_gpu_sim_library()
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_LOAD_ERROR = True, str(err)
        return None
    if path is None:
        _LIB_TRIED, _LIB_LOAD_ERROR = True, "library_not_found"
        return None
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_LOAD_ERROR = True, str(err)
        return None

    try:
        lib.angelo_gpu_sim_backend_info.argtypes = [ctypes.POINTER(_BackendInfoC)]
        lib.angelo_gpu_sim_backend_info.restype = None
        lib.angelo_gpu_sim_smoke_run.argtypes = [
            ctypes.POINTER(_SmokeDescC), _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_smoke_run.restype = ctypes.c_int32
        lib.angelo_gpu_sim_liquid_run.argtypes = [
            ctypes.POINTER(_LiquidDescC), _c_f32_p, _c_f32_p, _c_f32_p,
            ctypes.c_int32, _c_i32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_liquid_run.restype = ctypes.c_int32
        lib.angelo_gpu_sim_erosion_run.argtypes = [
            ctypes.POINTER(_ErosionDescC), _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_erosion_run.restype = ctypes.c_int32
        lib.angelo_gpu_sim_proc_texture.argtypes = [
            ctypes.POINTER(_ProcTexDescC), _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_proc_texture.restype = ctypes.c_int32
    except AttributeError as err:
        _LIB_TRIED, _LIB_LOAD_ERROR = True, f"stale_library: {err}"
        return None

    info = _BackendInfoC()
    lib.angelo_gpu_sim_backend_info(ctypes.byref(info))
    _HAS_GPU = bool(info.has_metal or info.has_cuda)
    _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_LOAD_ERROR = True, lib, str(path), ""
    return lib


def gpu_sim_backend_info():
    """Return hardware GPU compute capabilities (Metal/CUDA/HIP/oneAPI/CPU) and pool stats."""
    lib = _load_library()
    if lib is None:
        return {
            "available": False, "has_metal": False, "has_cuda": False, "has_hip": False, "has_oneapi": False,
            "recommended_backend": "NUMPY", "cpu_cores": os.cpu_count() or 1, "max_threads_per_group": 0,
            "pool_bytes_cached": 0, "pool_buffers_cached": 0, "device_name": "NumPy Fallback",
            "library_path": "", "load_error": _LIB_LOAD_ERROR, "fallback_reason": _LAST_FALLBACK_REASON,
        }
    from .gpu_sim_v31_bridge import query_backend_info_v2
    v2 = query_backend_info_v2(lib, _LIB_PATH, _LAST_FALLBACK_REASON)
    if v2 is not None:
        return v2
    info = _BackendInfoC()
    lib.angelo_gpu_sim_backend_info(ctypes.byref(info))
    return {
        "available": True, "has_metal": bool(info.has_metal), "has_cuda": bool(info.has_cuda),
        "has_hip": False, "has_oneapi": False, "pool_bytes_cached": 0, "pool_buffers_cached": 0,
        "recommended_backend": BACKEND_NAMES.get(int(info.recommended_backend), "CPU"),
        "cpu_cores": int(info.cpu_cores), "max_threads_per_group": int(info.max_threads_per_group),
        "device_name": info.device_name.decode("utf-8", errors="replace").strip(),
        "library_path": _LIB_PATH, "load_error": "", "fallback_reason": _LAST_FALLBACK_REASON,
    }


def _f32_ptr(arr):
    return arr.ctypes.data_as(_c_f32_p)


def run_smoke_native(p, fps=24.0, backend="AUTO"):
    """Dispatch 3D sparse smoke/fire Navier-Stokes to native Metal/CUDA/C++17 library."""
    lib = _load_library()
    if lib is None:
        _record_fallback("smoke", backend)
        return None
    n = int(p["grid_res"])
    dom = float(p["domain_size_m"])
    dt = min(0.15, 1.0 / max(1.0, float(fps)))
    is_fire = 1 if p["sim_mode"] == "FIRE_EXPLOSION" else 0
    ep = p["emitter_pos"]
    desc = _SmokeDescC(
        grid_res=n, frames=int(p["frames"]), is_fire=is_fire,
        jacobi_iters_a=10, jacobi_iters_b=8, domain_size_m=dom, dt=dt,
        buoyancy=float(p["buoyancy"]), vorticity=float(p["vorticity"]),
        cooling_rate=float(p["cooling_rate"]),
        fuel_rate=float(p["fuel_rate"]) if is_fire else 0.0,
        emitter_pos=(ctypes.c_float * 3)(float(ep[0]), float(ep[1]), float(ep[2])),
        emitter_radius=float(p["emitter_radius"]),
    )
    dens = np.zeros((n, n, n), dtype=np.float32)
    temp = np.zeros((n, n, n), dtype=np.float32)
    max_div = ctypes.c_float(0.0)
    rc = lib.angelo_gpu_sim_smoke_run(
        ctypes.byref(desc), _f32_ptr(dens), _f32_ptr(temp),
        ctypes.byref(max_div), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("smoke", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("smoke", backend, actual=used)
    return dens, temp, float(max_div.value), used


def run_liquid_native(pos_in, vel_in, h, rest_density, mass, viscosity, dt, frames,
                      substeps, pbf_iters, mn, mx, margin, collider_tris=None, backend="AUTO"):
    """Dispatch incompressible PBF/SPH liquid solver to native Metal/CUDA/C++17 library."""
    lib = _load_library()
    if lib is None:
        _record_fallback("liquid", backend)
        return None
    pos = np.ascontiguousarray(pos_in, dtype=np.float32).copy()
    vel = np.ascontiguousarray(vel_in, dtype=np.float32).copy()
    np_cnt = int(pos.shape[0])
    tris = np.ascontiguousarray(collider_tris, dtype=np.float32) if collider_tris is not None and len(collider_tris) else None
    ntris = int(tris.size // 9) if tris is not None else 0
    desc = _LiquidDescC(
        particle_count=np_cnt, frames=int(frames), substeps=int(substeps), pbf_iters=int(pbf_iters),
        dt=float(dt), h=float(h), rest_density=float(rest_density), mass=float(mass),
        viscosity=float(viscosity),
        domain_min=(ctypes.c_float * 3)(float(mn[0]), float(mn[1]), float(mn[2])),
        domain_max=(ctypes.c_float * 3)(float(mx[0]), float(mx[1]), float(mx[2])),
        margin=(ctypes.c_float * 3)(float(margin[0]), float(margin[1]), float(margin[2])),
    )
    hits = ctypes.c_int32(0)
    tri_p = _f32_ptr(tris) if ntris > 0 else _c_f32_p()
    rc = lib.angelo_gpu_sim_liquid_run(
        ctypes.byref(desc), _f32_ptr(pos), _f32_ptr(vel), tri_p, ntris,
        ctypes.byref(hits), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("liquid", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("liquid", backend, actual=used)
    return pos, vel, int(hits.value), used


def run_erosion_native(h_init, cell_m, h_steps, t_steps, rain_rate, evaporation, talus_angle_deg,
                       dt=0.2, ks=0.14, kd=0.12, kc=0.45, backend="AUTO"):
    """Dispatch hydraulic + thermal terrain erosion to native Metal/CUDA/C++17 library."""
    lib = _load_library()
    if lib is None:
        _record_fallback("erosion", backend)
        return None
    h = np.ascontiguousarray(h_init, dtype=np.float32).copy()
    n = int(h.shape[0])
    flow = np.zeros((n, n), dtype=np.float32)
    cliff = np.zeros((n, n), dtype=np.float32)
    sed = np.zeros((n, n), dtype=np.float32)
    desc = _ErosionDescC(
        grid_res=n, hydraulic_steps=int(h_steps), thermal_steps=int(t_steps),
        cell_m=float(cell_m), dt=float(dt), rain_rate=float(rain_rate),
        evaporation=float(evaporation), talus_angle_deg=float(talus_angle_deg),
        ks=float(ks), kd=float(kd), kc=float(kc),
    )
    rc = lib.angelo_gpu_sim_erosion_run(
        ctypes.byref(desc), _f32_ptr(h), _f32_ptr(flow), _f32_ptr(cliff), _f32_ptr(sed),
        BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("erosion", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("erosion", backend, actual=used)
    return h, flow, cliff, sed, used


def run_proc_texture_native(pattern, res, scale, detail, seed, backend="AUTO"):
    """Dispatch seamless 4D-torus procedural PBR map generation to native Metal/CUDA/C++17."""
    lib = _load_library()
    if lib is None:
        _record_fallback("proc_texture", backend)
        return None
    pat_id = PATTERN_CODES.get(str(pattern), 5)
    r = int(res)
    vpts = None
    vcnt = 0
    if pat_id == 4:
        k = max(2, int(round(float(scale))))
        vpts = np.ascontiguousarray(
            np.random.default_rng(int(seed)).uniform(0.0, float(k), (k * k, 2)), dtype=np.float32
        )
        vcnt = int(vpts.shape[0])
    alb = np.zeros((r, r, 3), dtype=np.float32)
    h = np.zeros((r, r), dtype=np.float32)
    rgh = np.zeros((r, r), dtype=np.float32)
    nrm = np.zeros((r, r, 3), dtype=np.float32)
    desc = _ProcTexDescC(
        pattern_id=pat_id, resolution=r, seed=int(seed), voronoi_count=vcnt,
        scale=float(scale), detail=float(detail),
        voronoi_pts=_f32_ptr(vpts) if vcnt > 0 else _c_f32_p(),
    )
    rc = lib.angelo_gpu_sim_proc_texture(
        ctypes.byref(desc), _f32_ptr(alb), _f32_ptr(h), _f32_ptr(rgh), _f32_ptr(nrm),
        BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("proc_texture", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("proc_texture", backend, actual=used)
    return alb, h, rgh, nrm, used


def proc_texture_numpy(pat, res, sc, det, seed):
    """Pure-NumPy fallback for seamless 4D-torus procedural PBR texture synthesis."""
    lin = np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32)
    vv, uu = np.meshgrid(lin, lin, indexing="ij")

    def _tnoise(freq, phase):
        a, b = uu * 2.0 * math.pi * freq, vv * 2.0 * math.pi * freq
        return 0.5 + 0.25 * np.sin(a + phase) * np.cos(b - phase) + 0.25 * np.cos(a * 2.0 - b + phase * 1.7)

    n1 = _tnoise(max(1.0, round(sc)), seed * 0.37)
    n2 = _tnoise(max(2.0, round(sc * 2.0)), seed * 1.13)
    if pat == "BRICK_MORTAR":
        rows, cols = max(2, int(round(sc))), max(2, int(round(sc * 0.5)))
        ub, vb = np.mod(uu * cols + 0.5 * np.floor(vv * rows), 1.0), np.mod(vv * rows, 1.0)
        mortar = np.clip(np.minimum(np.minimum(ub, 1.0 - ub), np.minimum(vb, 1.0 - vb)) / 0.08, 0.0, 1.0)
        h = np.clip(0.15 + 0.78 * mortar + 0.07 * det * n2, 0.0, 1.0)
        alb = np.stack([0.22 + 0.45 * mortar, 0.20 + 0.14 * mortar, 0.19 + 0.08 * mortar], axis=-1)
    elif pat == "FABRIC_WEAVE":
        k = max(2, int(round(sc * 2.0)))
        warp, weft = 0.5 + 0.5 * np.sin(uu * 2.0 * math.pi * k), 0.5 + 0.5 * np.sin(vv * 2.0 * math.pi * k)
        chk = ((np.floor(uu * k) + np.floor(vv * k)) % 2).astype(np.float32)
        h = np.clip(chk * warp + (1.0 - chk) * weft, 0.0, 1.0)
        alb = np.stack([0.22 + 0.25 * h, 0.30 + 0.25 * h, 0.48 + 0.22 * h], axis=-1)
    elif pat == "WOOD_GRAIN":
        h = np.clip(0.3 + 0.6 * (0.5 + 0.5 * np.sin((uu * round(sc) + 0.18 * n1) * 2.0 * math.pi)) + 0.1 * det * n2, 0.0, 1.0)
        alb = np.stack([0.32 + 0.34 * h, 0.19 + 0.20 * h, 0.10 + 0.10 * h], axis=-1)
    elif pat == "HEX_SCALES":
        k = max(2, int(round(sc)))
        gx, gy = uu * k, vv * k
        gxs, gys = np.mod(gx + 0.5 * np.floor(gy), 1.0) - 0.5, np.mod(gy, 1.0) - 0.5
        h = np.clip(1.0 - np.sqrt(gxs * gxs + gys * gys) * 2.1 + 0.08 * det * n2, 0.0, 1.0)
        alb = np.stack([0.16 + 0.22 * h, 0.42 + 0.30 * h, 0.48 + 0.28 * h], axis=-1)
    elif pat == "COBBLESTONE":
        k = max(2, int(round(sc)))
        gx, gy = uu * k, vv * k
        pts = np.random.default_rng(seed).uniform(0.0, k, (k * k, 2))
        d1, d2 = np.full_like(gx, 1e9), np.full_like(gx, 1e9)
        for px, py in pts:
            dx = np.minimum(np.abs(gx - px), k - np.abs(gx - px))
            dy = np.minimum(np.abs(gy - py), k - np.abs(gy - py))
            dist = np.sqrt(dx * dx + dy * dy)
            closer = dist < d1
            d2, d1 = np.where(closer, d1, np.minimum(d2, dist)), np.where(closer, dist, d1)
        h = np.clip(0.12 + 0.72 * np.clip((d2 - d1) / 0.14, 0, 1) * (0.55 + 0.45 * np.clip(1.0 - d1 * 1.15, 0, 1)) + 0.10 * det * n2, 0, 1)
        alb = np.stack([0.30 + 0.28 * h, 0.29 + 0.26 * h, 0.27 + 0.24 * h], axis=-1)
    else:
        h = np.clip(0.65 * n1 + 0.35 * det * n2, 0.0, 1.0)
        alb = np.stack([0.35 + 0.28 * h, 0.34 + 0.27 * h, 0.33 + 0.25 * h], axis=-1)
    rgh = np.clip(0.85 - 0.55 * h, 0.12, 0.95)
    dhx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 2.4
    dhy = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) * 2.4
    nlen = np.sqrt(dhx * dhx + dhy * dhy + 1.0)
    nrm = np.stack([0.5 * (-dhx / nlen) + 0.5, 0.5 * (-dhy / nlen) + 0.5, 0.5 * (1.0 / nlen) + 0.5], axis=-1)
    return alb.astype(np.float32), h.astype(np.float32), rgh.astype(np.float32), nrm.astype(np.float32)
