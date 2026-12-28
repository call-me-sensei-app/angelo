# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes bridge for Angelo v4.0.0 MARS Silicon C++17/GPU engines (NO_NUMPY_OK).

Lazy-loads ``libbf_intern_angelo_gpu_sim.{dylib,so,dll}`` across macOS, Windows, and Linux
(honoring ``ANGELO_GPU_SIM_LIB`` in dev/test builds) and binds both ``angelo_mars_forge_api.h``
and ``angelo_mars_spatial_api.h`` with ``hasattr()`` guards so partial builds never crash.
"""

import ctypes, os, platform, sys
from pathlib import Path

_c_f32_p, _c_i32_p, _c_i64_p = ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int64)
_c_f32_3 = ctypes.c_float * 3

CLIP_LEFT, CLIP_RIGHT, CLIP_BOTTOM, CLIP_TOP = 1, 2, 4, 8
BACKEND_CODES = {"AUTO": 0, "METAL": 1, "CUDA": 2, "CPU": 3, "HIP": 4, "ONEAPI": 5}
BACKEND_NAMES = {0: "AUTO", 1: "METAL", 2: "CUDA", 3: "CPU", 4: "HIP", 5: "ONEAPI"}
PRIM_TYPE_NAMES = {0: "MESH_FALLBACK", 1: "BOX", 2: "SPHERE", 3: "CYLINDER", 4: "CONE", 5: "TORUS"}
SDF_OPCODES = {
    "sphere": 0, "box": 1, "cyl": 2, "torus": 3, "cone": 4, "capsule": 5,
    "union": 10, "diff": 11, "intersect": 12, "smooth_union": 13, "smooth_diff": 14,
    "smooth_intersect": 15, "translate": 20, "scale": 21,
}
RPN_OPCODES = {
    "imm": 0, "u": 1, "v": 2, "x": 3, "y": 4, "i": 5, "j": 6,
    "add": 10, "sub": 11, "mul": 12, "div": 13, "pow": 14, "mod": 15, "min": 16, "max": 17,
    "neg": 20, "abs": 21, "sin": 22, "cos": 23, "tan": 24, "sqrt": 25, "exp": 26, "log": 27,
    "floor": 28, "clamp01": 29, "value_noise2d": 30, "fbm2d": 31,
}
_SPATIAL_SYMS = ("angelo_mars_bvh_create", "angelo_mars_bvh_destroy", "angelo_mars_bvh_ray_batch", "angelo_mars_bvh_camera_audit", "angelo_mars_bvh_auto_frame_sweep", "angelo_mars_silva_colonize", "angelo_mars_ransac_fit_primitive")
_FORGE_SYMS = ("angelo_mars_sdf_eval_grid", "angelo_mars_marching_cubes", "angelo_mars_rpn_eval_grid", "angelo_mars_mesh_gear", "angelo_mars_mesh_lathe")
_HEAP_SYMS = ("angelo_mars_gpu_heap_alloc", "angelo_mars_gpu_heap_upload", "angelo_mars_gpu_heap_download", "angelo_mars_gpu_heap_host_ptr", "angelo_mars_gpu_heap_release", "angelo_mars_gpu_heap_stats")

class _BackendInfoC(ctypes.Structure):
    _fields_ = [("has_metal", ctypes.c_int32), ("has_cuda", ctypes.c_int32), ("recommended_backend", ctypes.c_int32), ("cpu_cores", ctypes.c_int32), ("max_threads_per_group", ctypes.c_int32), ("device_name", ctypes.c_char * 128)]

class _PrimFitC(ctypes.Structure):
    _fields_ = [("prim_type", ctypes.c_int32), ("center", ctypes.c_float * 3), ("dims", ctypes.c_float * 3), ("axis", ctypes.c_float * 3), ("major_r", ctypes.c_float), ("minor_r", ctypes.c_float), ("r_bottom", ctypes.c_float), ("r_top", ctypes.c_float), ("rms_error", ctypes.c_float), ("max_error", ctypes.c_float), ("inlier_ratio", ctypes.c_float)]

class _SdfOpC(ctypes.Structure):
    _fields_ = [("opcode", ctypes.c_int32), ("arg0", ctypes.c_int32), ("arg1", ctypes.c_int32), ("p", ctypes.c_float * 8)]

class _RpnInstrC(ctypes.Structure):
    _fields_ = [("op", ctypes.c_int32), ("imm", ctypes.c_float)]

_LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ENV_SIG, _LIB_ERROR = None, False, "", None, ""

def _try_numpy():
    try: import numpy as np; return np
    except ImportError: return None

def _f32_ptr(arr): return arr.ctypes.data_as(_c_f32_p) if arr is not None else _c_f32_p()
def _i32_ptr(arr): return arr.ctypes.data_as(_c_i32_p) if arr is not None else _c_i32_p()
def _vec3_c(v): return _c_f32_3(float(v[0]), float(v[1]), float(v[2]))
def _backend_code(b): return int(b) if isinstance(b, int) else BACKEND_CODES.get(str(b or "AUTO").upper(), 0)
def _library_filename():
    return "libbf_intern_angelo_gpu_sim.dylib" if sys.platform == "darwin" else ("bf_intern_angelo_gpu_sim.dll" if sys.platform == "win32" else "libbf_intern_angelo_gpu_sim.so")


def _is_release_install():
    ed = Path(sys.executable).resolve().parent
    markers = [ed / "agent-runtime-release.json", ed.parent / "Resources" / "agent-runtime-release.json", ed.parent / "agent-runtime-release.json"]
    try:
        import bpy
        for sc in ("SYSTEM", "LOCAL"):
            try: rp = bpy.utils.resource_path(sc)
            except (TypeError, ValueError): rp = ""
            if rp: p = Path(rp); markers.extend([p / "agent-runtime-release.json", p.parent / "agent-runtime-release.json"])
    except ImportError: pass
    return any(m.is_file() for m in markers)

def _find_library():
    if not _is_release_install():
        env_p = os.environ.get("ANGELO_GPU_SIM_LIB", "").strip()
        if env_p and Path(env_p).is_file(): return Path(env_p)
    try:
        from . import gpu_sim_native_bridge as _base
        if (found := _base.find_gpu_sim_library()) is not None: return Path(found)
    except Exception: pass
    fn, here = _library_filename(), Path(__file__).resolve().parent
    cands = [here / fn, here / "native" / fn]
    if len(here.parents) >= 4:
        app_root = here.parents[3]
        cands.extend([app_root / "lib" / fn, app_root / "blender.shared" / fn, app_root / "Resources" / "lib" / fn, app_root / fn])
    try:
        import bpy
        for sc in ("SYSTEM_LIBS", "LOCAL", "SYSTEM"):
            try: rp = bpy.utils.resource_path(sc)
            except (TypeError, ValueError): rp = ""
            if rp:
                p = Path(rp)
                cands.extend([p / fn, p / "lib" / fn, p / "blender.shared" / fn, p / "scripts" / "addons_core" / "angelo_agent" / fn, p.parent / "lib" / fn, p.parent / "blender.shared" / fn, p.parent / "Resources" / "lib" / fn])
        if (bp := getattr(bpy.app, "binary_path", "")):
            bd = Path(bp).resolve().parent
            cands.extend([bd / fn, bd / "lib" / fn, bd / "blender.shared" / fn, bd.parent / "Resources" / "lib" / fn])
    except ImportError: pass
    ed = Path(sys.executable).resolve().parent
    cands.extend([ed / fn, ed / "lib" / fn, ed / "blender.shared" / fn, ed.parent / "Resources" / "lib" / fn, ed.parent / "lib" / fn, ed.parent / "blender.shared" / fn])
    if len(ed.parents) >= 3:
        py_root = ed.parents[2]
        cands.extend([py_root / "lib" / fn, py_root / "blender.shared" / fn, py_root / "Resources" / "lib" / fn, py_root / fn])
    seen = set()
    for c in cands:
        if (k := str(c)) not in seen:
            seen.add(k)
            if c.is_file(): return c
    return None


def _configure_library(lib):
    c32, c64, cu32, cf32, cvp = ctypes.c_int32, ctypes.c_int64, ctypes.c_uint32, ctypes.c_float, ctypes.c_void_p
    protos = (
        # Spatial / BVH / Silva / RANSAC (angelo_mars_spatial_api.h)
        ("angelo_mars_bvh_create", [_c_f32_p, c32, _c_i32_p, c32, _c_i32_p], c64),
        ("angelo_mars_bvh_destroy", [c64], c32),
        ("angelo_mars_bvh_ray_batch", [c64, _c_f32_p, _c_f32_p, _c_f32_p, c32, c32, _c_f32_p, _c_i32_p, _c_i32_p, _c_f32_p], c32),
        ("angelo_mars_bvh_camera_audit", [c64, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, cf32, cf32, c32, c32, c32, _c_f32_p, _c_i32_p, _c_i32_p, _c_i32_p, _c_i32_p], c32),
        ("angelo_mars_bvh_auto_frame_sweep", [c64, _c_f32_p, _c_f32_p, cf32, cf32, cf32, c32, c32, cf32, cf32, _c_f32_p, _c_f32_p, _c_f32_p], c32),
        ("angelo_mars_silva_colonize", [_c_f32_p, cf32, cf32, _c_f32_p, c32, _c_f32_p, cf32, cu32, c32, _c_f32_p, _c_i32_p, _c_f32_p, _c_i32_p], c32),
        ("angelo_mars_ransac_fit_primitive", [_c_f32_p, c32, cf32, cu32, ctypes.POINTER(_PrimFitC)], c32),
        # Forge / SDF / MC / RPN / Mesh / GPU-Heap (angelo_mars_forge_api.h)
        ("angelo_mars_sdf_eval_grid", [ctypes.POINTER(_SdfOpC), c32, _c_f32_p, _c_f32_p, c32, c32, c32, _c_f32_p, c32], c32),
        ("angelo_mars_marching_cubes", [_c_f32_p, _c_f32_p, _c_f32_p, c32, c32, c32, cf32, c32, c32, c32, _c_f32_p, _c_i32_p, _c_f32_p, _c_i32_p, _c_i32_p], c32),
        ("angelo_mars_rpn_eval_grid", [ctypes.POINTER(_RpnInstrC), c32, ctypes.POINTER(_RpnInstrC), c32, ctypes.POINTER(_RpnInstrC), c32, c32, c32, cf32, cf32, cf32, cf32, _c_f32_p, c32], c32),
        ("angelo_mars_mesh_gear", [c32, cf32, cf32, cf32, cf32, c32, c32, _c_f32_p, _c_i32_p, _c_i32_p, _c_i32_p], c32),
        ("angelo_mars_mesh_lathe", [_c_f32_p, c32, c32, c32, c32, c32, _c_f32_p, _c_i32_p, _c_f32_p, _c_i32_p, _c_i32_p], c32),
        ("angelo_mars_gpu_heap_alloc", [c64, c32], c64),
        ("angelo_mars_gpu_heap_upload", [c64, cvp, c64, c64], c32),
        ("angelo_mars_gpu_heap_download", [c64, cvp, c64, c64], c32),
        ("angelo_mars_gpu_heap_host_ptr", [c64], cvp),
        ("angelo_mars_gpu_heap_release", [c64], c32),
        ("angelo_mars_gpu_heap_stats", [_c_i64_p, _c_i32_p, _c_i32_p, _c_i32_p], None),
        ("angelo_gpu_sim_backend_info", [ctypes.POINTER(_BackendInfoC)], None),
    )
    for name, argtypes, restype in protos:
        if (fn := getattr(lib, name, None)) is not None:
            fn.argtypes, fn.restype = argtypes, restype


def reset_cache():
    """Reset the cached native library handle (e.g. when switching ``ANGELO_GPU_SIM_LIB``)."""
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ENV_SIG, _LIB_ERROR
    _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ENV_SIG, _LIB_ERROR = None, False, "", None, ""

def _load_library():
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ENV_SIG, _LIB_ERROR
    env_sig = os.environ.get("ANGELO_GPU_SIM_LIB", "").strip()
    if _LIB_TRIED and env_sig == _LIB_ENV_SIG: return _LIB_CACHE
    _LIB_ENV_SIG = env_sig
    try:
        path = _find_library()
        lib = ctypes.CDLL(str(path)) if path is not None else None
    except OSError as err:
        _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_ERROR = True, None, "", str(err); return None
    if lib is None:
        _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_ERROR = True, None, "", "library_not_found"; return None
    _configure_library(lib)
    _LIB_TRIED, _LIB_CACHE, _LIB_PATH, _LIB_ERROR = True, lib, str(path), ""
    return lib


def silicon_capabilities():
    """Return MARS Silicon native availability & backend capabilities (safe without NumPy/bpy)."""
    lib = _load_library()
    if lib is None:
        return {"available": False, "forge_ready": False, "spatial_ready": False, "gpu_heap_ready": False, "backend_name": "UNAVAILABLE", "unified_memory": False, "lib_path": ""}
    spatial_ready = all(hasattr(lib, s) for s in _SPATIAL_SYMS)
    forge_ready = all(hasattr(lib, s) for s in _FORGE_SYMS)
    gpu_heap_ready = all(hasattr(lib, s) for s in _HEAP_SYMS)
    backend_name, unified = "CPU", False
    if gpu_heap_ready:
        lb, lc, bk, uma = ctypes.c_int64(0), ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0)
        lib.angelo_mars_gpu_heap_stats(ctypes.byref(lb), ctypes.byref(lc), ctypes.byref(bk), ctypes.byref(uma))
        backend_name, unified = BACKEND_NAMES.get(int(bk.value), "CPU"), bool(uma.value)
    elif hasattr(lib, "angelo_gpu_sim_backend_info"):
        info = _BackendInfoC()
        lib.angelo_gpu_sim_backend_info(ctypes.byref(info))
        backend_name = BACKEND_NAMES.get(int(info.recommended_backend), "CPU")
        unified = bool(info.has_metal) and sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64")
    return {
        "available": bool(spatial_ready or forge_ready or gpu_heap_ready),
        "forge_ready": forge_ready, "spatial_ready": spatial_ready, "gpu_heap_ready": gpu_heap_ready,
        "backend_name": backend_name, "unified_memory": unified, "lib_path": _LIB_PATH,
    }


class NativeBvhOracle:
    """Zero-copy C++17 8-bin SAH-BVH multi-ray oracle for MARS-04 SILICON-ORACLE."""

    __slots__ = ("_lib", "_handle", "num_verts", "num_tris")

    def __init__(self, verts, tris, tri_obj_ids=None):
        self._lib, self._handle = None, 0
        np, lib = _try_numpy(), _load_library()
        if np is None or lib is None or not hasattr(lib, "angelo_mars_bvh_create"):
            raise RuntimeError("Native SAH-BVH spatial engine unavailable")
        v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
        t_arr = np.ascontiguousarray(tris, dtype=np.int32).reshape(-1, 3)
        if v_arr.shape[0] == 0 or t_arr.shape[0] == 0:
            raise ValueError("verts and tris must be non-empty")
        o_arr = np.ascontiguousarray(tri_obj_ids, dtype=np.int32).reshape(-1) if tri_obj_ids is not None else None
        if o_arr is not None and o_arr.shape[0] != t_arr.shape[0]:
            raise ValueError("tri_obj_ids length must match num_tris")
        handle = int(lib.angelo_mars_bvh_create(_f32_ptr(v_arr), int(v_arr.shape[0]), _i32_ptr(t_arr), int(t_arr.shape[0]), _i32_ptr(o_arr)))
        if handle <= 0:
            raise RuntimeError("angelo_mars_bvh_create failed to construct SAH-BVH")
        self._lib, self._handle, self.num_verts, self.num_tris = lib, handle, int(v_arr.shape[0]), int(t_arr.shape[0])

    @classmethod
    def try_create(cls, verts, tris, tri_obj_ids=None):
        """Return a ``NativeBvhOracle`` or ``None`` if native spatial symbols are absent."""
        lib = _load_library()
        if _try_numpy() is None or lib is None or not hasattr(lib, "angelo_mars_bvh_create"):
            return None
        try: return cls(verts, tris, tri_obj_ids=tri_obj_ids)
        except Exception: return None

    def close(self):
        if self._handle > 0 and self._lib is not None and hasattr(self._lib, "angelo_mars_bvh_destroy"):
            h, self._handle = self._handle, 0
            self._lib.angelo_mars_bvh_destroy(h)

    def __enter__(self): return self
    def __exit__(self, _et, _ev, _tb): self.close(); return False
    def __del__(self):
        try: self.close()
        except Exception: pass

    def ray_batch(self, origins, dirs, t_max=None, ignore_obj_id=-1, return_normals=True):
        """Trace ``(R, 3)`` rays in parallel C++17, returning hit distance, tri, obj, and normals."""
        if self._handle <= 0: raise RuntimeError("NativeBvhOracle has been closed")
        np = _try_numpy()
        orig, d_arr = np.ascontiguousarray(origins, dtype=np.float32).reshape(-1, 3), np.ascontiguousarray(dirs, dtype=np.float32).reshape(-1, 3)
        nr = int(orig.shape[0])
        if d_arr.shape[0] != nr: raise ValueError("origins and dirs ray counts must match")
        tm = (np.full(nr, float(t_max), dtype=np.float32) if isinstance(t_max, (int, float)) else np.ascontiguousarray(t_max, dtype=np.float32).reshape(-1)) if t_max is not None else None
        if tm is not None and tm.shape[0] != nr: raise ValueError("t_max length must match num_rays")
        out_t, out_tri, out_obj = np.empty(nr, dtype=np.float32), np.empty(nr, dtype=np.int32), np.empty(nr, dtype=np.int32)
        out_nrm = np.empty((nr, 3), dtype=np.float32) if return_normals else None
        rc = int(self._lib.angelo_mars_bvh_ray_batch(self._handle, _f32_ptr(orig), _f32_ptr(d_arr), _f32_ptr(tm), nr, int(ignore_obj_id), _f32_ptr(out_t), _i32_ptr(out_tri), _i32_ptr(out_obj), _f32_ptr(out_nrm)))
        if rc != 0: raise RuntimeError(f"angelo_mars_bvh_ray_batch failed (rc={rc})")
        return {"hit_t": out_t, "hit_tri": out_tri, "hit_obj": out_obj, "hit_normal": out_nrm}

    def camera_audit(self, cam_pos, cam_fwd, cam_right, cam_up, tan_half_fov_x, tan_half_fov_y, grid_w=32, grid_h=32, subject_obj_id=0):
        """Audit primary camera visibility, occlusion, top occluder, and 4-bit L/R/B/T clipping."""
        if self._handle <= 0: raise RuntimeError("NativeBvhOracle has been closed")
        vp, hs, oc, to, cm = ctypes.c_float(0.0), ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(-1), ctypes.c_int32(0)
        rc = int(self._lib.angelo_mars_bvh_camera_audit(self._handle, _vec3_c(cam_pos), _vec3_c(cam_fwd), _vec3_c(cam_right), _vec3_c(cam_up), float(tan_half_fov_x), float(tan_half_fov_y), int(grid_w), int(grid_h), int(subject_obj_id), ctypes.byref(vp), ctypes.byref(hs), ctypes.byref(oc), ctypes.byref(to), ctypes.byref(cm)))
        if rc != 0: raise RuntimeError(f"angelo_mars_bvh_camera_audit failed (rc={rc})")
        m = int(cm.value)
        return {"visible_pct": float(vp.value), "hit_subject": int(hs.value), "occluded": int(oc.value), "top_occluder_obj": int(to.value), "edge_clipped_mask": m, "clipped_edges": [lbl for bit, lbl in ((CLIP_LEFT, "LEFT"), (CLIP_RIGHT, "RIGHT"), (CLIP_BOTTOM, "BOTTOM"), (CLIP_TOP, "TOP")) if m & bit]}

    def auto_frame_sweep(self, subj_min, subj_max, radius=0.0, lens_mm=50.0, sensor_mm=36.0, subject_obj_id=0, num_azimuths=36, base_azimuth_deg=-90.0, base_elevation_deg=12.0):
        """Sweep ``num_azimuths`` camera angles in parallel C++17 to maximize unobstructed visibility."""
        if self._handle <= 0: raise RuntimeError("NativeBvhOracle has been closed")
        pos, off, vis = _c_f32_3(0.0, 0.0, 0.0), ctypes.c_float(0.0), ctypes.c_float(0.0)
        rc = int(self._lib.angelo_mars_bvh_auto_frame_sweep(self._handle, _vec3_c(subj_min), _vec3_c(subj_max), float(radius), float(lens_mm), float(sensor_mm), int(subject_obj_id), int(num_azimuths), float(base_azimuth_deg), float(base_elevation_deg), pos, ctypes.byref(off), ctypes.byref(vis)))
        if rc != 0: raise RuntimeError(f"angelo_mars_bvh_auto_frame_sweep failed (rc={rc})")
        return {"cam_pos": [float(pos[0]), float(pos[1]), float(pos[2])], "offset_deg": float(off.value), "visible_pct": float(vis.value)}


def _pack_obstacles_f32(obstacles, np):
    if obstacles is None or len(obstacles) == 0:
        return None, 0
    if isinstance(obstacles, np.ndarray) and obstacles.ndim == 2 and obstacles.shape[1] == 6:
        arr = np.ascontiguousarray(obstacles, dtype=np.float32)
        return arr, int(arr.shape[0])
    rows = [[ob["min"][0], ob["min"][1], ob["min"][2], ob["max"][0], ob["max"][1], ob["max"][2]] if isinstance(ob, dict) else ([ob[0][0], ob[0][1], ob[0][2], ob[1][0], ob[1][1], ob[1][2]] if len(ob) == 2 and hasattr(ob[0], "__len__") else list(ob[:6])) for ob in obstacles]
    arr = np.ascontiguousarray(rows, dtype=np.float32)
    return arr, int(arr.shape[0])


def silva_colonize_native(root_pos, target_height, crown_radius, obstacles=None, sun_dir=(0.0, 0.0, 1.0), phototropism=0.35, seed=1, max_nodes=250):
    """Run native Philox-4x32-10 Space-Colonization with obstacle avoidance & Murray pipe radii."""
    np, lib = _try_numpy(), _load_library()
    if np is None or lib is None or not hasattr(lib, "angelo_mars_silva_colonize"):
        return None
    cap = max(2, min(8192, int(max_nodes)))
    obs_arr, n_obs = _pack_obstacles_f32(obstacles, np)
    out_xyz, out_par, out_rad, out_n = np.empty((cap, 3), dtype=np.float32), np.empty(cap, dtype=np.int32), np.empty(cap, dtype=np.float32), ctypes.c_int32(0)
    rc = int(lib.angelo_mars_silva_colonize(_vec3_c(root_pos), float(target_height), float(crown_radius), _f32_ptr(obs_arr), n_obs, _vec3_c(sun_dir), float(phototropism), int(seed) & 0xFFFFFFFF, cap, _f32_ptr(out_xyz), _i32_ptr(out_par), _f32_ptr(out_rad), ctypes.byref(out_n)))
    if rc != 0:
        return None
    n = max(0, min(cap, int(out_n.value)))
    return {"nodes": out_xyz[:n].copy(), "parents": out_par[:n].copy(), "radii": out_rad[:n].copy(), "num_nodes": n}


def ransac_fit_native(verts, tolerance=0.035, seed=1):
    """Fit BOX / SPHERE / CYLINDER / CONE / TORUS / MESH_FALLBACK in native C++17 RANSAC + PCA."""
    np, lib = _try_numpy(), _load_library()
    if np is None or lib is None or not hasattr(lib, "angelo_mars_ransac_fit_primitive"):
        return None
    v_arr = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3)
    if v_arr.shape[0] < 4:
        return None
    fit = _PrimFitC()
    if int(lib.angelo_mars_ransac_fit_primitive(_f32_ptr(v_arr), int(v_arr.shape[0]), float(tolerance), int(seed) & 0xFFFFFFFF, ctypes.byref(fit))) != 0:
        return None
    pt = int(fit.prim_type)
    return {
        "prim_type": pt, "primitive": PRIM_TYPE_NAMES.get(pt, "MESH_FALLBACK"),
        "center": [float(fit.center[0]), float(fit.center[1]), float(fit.center[2])],
        "dims": [float(fit.dims[0]), float(fit.dims[1]), float(fit.dims[2])],
        "axis": [float(fit.axis[0]), float(fit.axis[1]), float(fit.axis[2])],
        "major_r": float(fit.major_r), "minor_r": float(fit.minor_r),
        "r_bottom": float(fit.r_bottom), "r_top": float(fit.r_top),
        "rms_error": float(fit.rms_error), "max_error": float(fit.max_error), "inlier_ratio": float(fit.inlier_ratio),
    }


def eval_sdf_and_mc_native(ops, bmin, bmax, nx, ny=None, nz=None, *, iso=0.0, qef_snap=True, max_verts=0, max_tris=0, return_normals=False, backend="AUTO"):
    """Evaluate SDF CSG DAG + watertight Marching Cubes via Forge C-ABI, or ``None`` if absent."""
    np, lib = _try_numpy(), _load_library()
    if np is None or lib is None or not (hasattr(lib, "angelo_mars_sdf_eval_grid") and hasattr(lib, "angelo_mars_marching_cubes")):
        return None
    n_ops = len(ops)
    if not (1 <= n_ops <= 64): return None
    c_ops = (_SdfOpC * n_ops)()
    for i, op in enumerate(ops):
        oc = op["opcode"] if isinstance(op, dict) else op[0]
        a0 = op.get("arg0", -1) if isinstance(op, dict) else op[1]
        a1 = op.get("arg1", -1) if isinstance(op, dict) else op[2]
        ps = list(op.get("p", ()) if isinstance(op, dict) else op[3])
        ps = (ps + [0.0] * 8)[:8]
        c_ops[i] = _SdfOpC(opcode=(SDF_OPCODES[oc] if isinstance(oc, str) else int(oc)), arg0=int(a0), arg1=int(a1), p=(ctypes.c_float * 8)(*(float(v) for v in ps)))
    nx_i, ny_i, nz_i = int(nx), int(nx if ny is None else ny), int(nx if nz is None else nz)
    b0, b1, field = _vec3_c(bmin), _vec3_c(bmax), np.empty((nz_i, ny_i, nx_i), dtype=np.float32)
    b_used = int(lib.angelo_mars_sdf_eval_grid(c_ops, n_ops, b0, b1, nx_i, ny_i, nz_i, _f32_ptr(field), _backend_code(backend)))
    if b_used <= 0: return None
    mv = int(max_verts) if max_verts > 0 else max(8192, min(4_000_000, nx_i * ny_i * nz_i * 2))
    mt = int(max_tris) if max_tris > 0 else max(8192, min(4_000_000, nx_i * ny_i * nz_i * 2))
    out_v, out_t = np.empty((mv, 3), dtype=np.float32), np.empty((mt, 3), dtype=np.int32)
    out_n = np.empty((mv, 3), dtype=np.float32) if return_normals else None
    nv, nt = ctypes.c_int32(0), ctypes.c_int32(0)
    if int(lib.angelo_mars_marching_cubes(_f32_ptr(field), b0, b1, nx_i, ny_i, nz_i, float(iso), 1 if qef_snap else 0, mv, mt, _f32_ptr(out_v), _i32_ptr(out_t), _f32_ptr(out_n), ctypes.byref(nv), ctypes.byref(nt))) != 0:
        return None
    nvi, nti = int(nv.value), int(nt.value)
    res = {"verts": out_v[:nvi].copy(), "tris": out_t[:nti].copy(), "backend": BACKEND_NAMES.get(b_used, "CPU")}
    if return_normals: res["normals"] = out_n[:nvi].copy()
    return res


def _pack_rpn(prog):
    if not prog: return ctypes.POINTER(_RpnInstrC)(), 0
    arr = (_RpnInstrC * len(prog))()
    for i, ins in enumerate(prog):
        op, imm = (ins["op"], ins.get("imm", 0.0)) if isinstance(ins, dict) else (ins[0], ins[1] if len(ins) > 1 else 0.0)
        arr[i] = _RpnInstrC(op=(RPN_OPCODES[op] if isinstance(op, str) else int(op)), imm=float(imm))
    return arr, len(prog)


def eval_rpn_grid_native(prog_x, prog_y, prog_z, nu, nv, u0=0.0, u1=1.0, v0=0.0, v1=1.0, *, backend="AUTO"):
    """Evaluate sandboxed RPN parametric surface ``(nu, nv, 3)`` via native Forge JIT, or ``None``."""
    np, lib = _try_numpy(), _load_library()
    if np is None or lib is None or not hasattr(lib, "angelo_mars_rpn_eval_grid"):
        return None
    (px, lx), (py, ly), (pz, lz) = _pack_rpn(prog_x), _pack_rpn(prog_y), _pack_rpn(prog_z)
    out = np.empty((int(nv), int(nu), 3), dtype=np.float32)
    b_used = int(lib.angelo_mars_rpn_eval_grid(px, lx, py, ly, pz, lz, int(nu), int(nv), float(u0), float(u1), float(v0), float(v1), _f32_ptr(out), _backend_code(backend)))
    return (out, BACKEND_NAMES.get(b_used, "CPU")) if b_used > 0 else None


def mesh_gear_native(teeth=16, module=0.1, thickness=0.2, bore_r=0.0, pressure_deg=20.0):
    """Generate watertight involute spur gear ``(verts, tris)`` via Forge kernel, or ``None``."""
    np, lib = _try_numpy(), _load_library()
    if np is None or lib is None or not hasattr(lib, "angelo_mars_mesh_gear"):
        return None
    ti = max(4, int(teeth))
    mv, mt = ti * 64 + 128, ti * 128 + 256
    ov, ot, nv, nt = np.empty((mv, 3), dtype=np.float32), np.empty((mt, 3), dtype=np.int32), ctypes.c_int32(0), ctypes.c_int32(0)
    rc = int(lib.angelo_mars_mesh_gear(ti, float(module), float(thickness), float(bore_r), float(pressure_deg), mv, mt, _f32_ptr(ov), _i32_ptr(ot), ctypes.byref(nv), ctypes.byref(nt)))
    return (ov[:int(nv.value)].copy(), ot[:int(nt.value)].copy()) if rc == 0 else None


def mesh_lathe_native(profile_rz, segs=32, cap_ends=True, *, return_uvs=False):
    """Generate watertight lathe revolution mesh via native Forge kernel, or ``None``."""
    np, lib = _try_numpy(), _load_library()
    if np is None or lib is None or not hasattr(lib, "angelo_mars_mesh_lathe"):
        return None
    prof, si = np.ascontiguousarray(profile_rz, dtype=np.float32).reshape(-1, 2), max(3, int(segs))
    mv, mt = (int(prof.shape[0]) + 4) * (si + 2) + 8, (int(prof.shape[0]) + 4) * si * 2 + 16
    ov, ot = np.empty((mv, 3), dtype=np.float32), np.empty((mt, 3), dtype=np.int32)
    ouv = np.empty((mv, 2), dtype=np.float32) if return_uvs else None
    nv, nt = ctypes.c_int32(0), ctypes.c_int32(0)
    rc = int(lib.angelo_mars_mesh_lathe(_f32_ptr(prof), int(prof.shape[0]), si, 1 if cap_ends else 0, mv, mt, _f32_ptr(ov), _i32_ptr(ot), _f32_ptr(ouv), ctypes.byref(nv), ctypes.byref(nt)))
    if rc != 0: return None
    nvi, nti = int(nv.value), int(nt.value)
    return (ov[:nvi].copy(), ot[:nti].copy(), ouv[:nvi].copy()) if return_uvs else (ov[:nvi].copy(), ot[:nti].copy())


class NativeGpuHeap:
    """Persistent GPU / UMA zero-copy buffer backed by ``angelo_mars_gpu_heap_*``."""

    __slots__ = ("_lib", "_handle", "nbytes")

    def __init__(self, num_bytes, backend="AUTO"):
        self._lib, self._handle, self.nbytes = None, 0, int(num_bytes)
        lib = _load_library()
        if lib is None or not all(hasattr(lib, s) for s in _HEAP_SYMS): raise RuntimeError("Native GPU heap unavailable")
        h = int(lib.angelo_mars_gpu_heap_alloc(ctypes.c_int64(self.nbytes), _backend_code(backend)))
        if h <= 0: raise RuntimeError("angelo_mars_gpu_heap_alloc failed")
        self._lib, self._handle = lib, h

    @classmethod
    def try_alloc(cls, num_bytes, backend="AUTO"):
        lib = _load_library()
        if lib is None or not all(hasattr(lib, s) for s in _HEAP_SYMS): return None
        try: return cls(num_bytes, backend=backend)
        except Exception: return None

    def host_ptr(self): return int(self._lib.angelo_mars_gpu_heap_host_ptr(self._handle) or 0) if self._handle > 0 else 0
    def as_array(self, dtype="float32"):
        np, ptr = _try_numpy(), self.host_ptr()
        if np is None or not ptr: return None
        dt = np.dtype(dtype)
        return np.frombuffer((ctypes.c_uint8 * self.nbytes).from_address(ptr), dtype=dt, count=self.nbytes // dt.itemsize)

    def upload(self, data, offset=0):
        np = _try_numpy()
        arr = np.ascontiguousarray(data) if np is not None else bytes(data)
        ptr = arr.ctypes.data if np is not None else ctypes.cast(ctypes.c_char_p(arr), ctypes.c_void_p).value
        nb = int(arr.nbytes if np is not None else len(arr))
        if int(self._lib.angelo_mars_gpu_heap_upload(self._handle, ctypes.c_void_p(ptr), ctypes.c_int64(nb), ctypes.c_int64(offset))) != 0:
            raise RuntimeError("angelo_mars_gpu_heap_upload failed")

    def download(self, out_buf, offset=0):
        if int(self._lib.angelo_mars_gpu_heap_download(self._handle, ctypes.c_void_p(out_buf.ctypes.data), ctypes.c_int64(out_buf.nbytes), ctypes.c_int64(offset))) != 0:
            raise RuntimeError("angelo_mars_gpu_heap_download failed")
        return out_buf

    @staticmethod
    def stats():
        lib = _load_library()
        if lib is None or not hasattr(lib, "angelo_mars_gpu_heap_stats"): return None
        lb, lc, bk, uma = ctypes.c_int64(0), ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0)
        lib.angelo_mars_gpu_heap_stats(ctypes.byref(lb), ctypes.byref(lc), ctypes.byref(bk), ctypes.byref(uma))
        return {"live_bytes": int(lb.value), "live_buffers": int(lc.value), "backend": BACKEND_NAMES.get(int(bk.value), "CPU"), "unified_memory": bool(uma.value)}

    def close(self):
        if self._handle > 0 and self._lib is not None:
            h, self._handle = self._handle, 0
            self._lib.angelo_mars_gpu_heap_release(h)

    def __enter__(self): return self
    def __exit__(self, _et, _ev, _tb): self.close(); return False
    def __del__(self):
        try: self.close()
        except Exception: pass


def native_bvh_from_meshes(subj_bvhs, occ_bvhs):
    """Pack subject (obj_id=0) & occluder (obj_id=1..N) meshes into one ``NativeBvhOracle`` or ``None``."""
    np = _try_numpy()
    if np is None or not silicon_capabilities().get("spatial_ready"):
        return None
    v_parts, t_parts, id_parts, v_off = [], [], [], 0
    for is_occ, group in ((False, subj_bvhs), (True, occ_bvhs)):
        for k, b in enumerate(group):
            if len(b.verts) and len(b.tris):
                v_parts.append(np.asarray(b.verts, dtype=np.float32))
                t_parts.append(np.asarray(b.tris, dtype=np.int32) + v_off)
                id_parts.append(np.full(len(b.tris), (k + 1) if is_occ else 0, dtype=np.int32))
                v_off += len(b.verts)
    if not t_parts:
        return None
    return NativeBvhOracle.try_create(np.vstack(v_parts), np.vstack(t_parts), np.concatenate(id_parts))


def native_bvh_audit_camera(nbvh, occ_bvhs, all_v, pos, right, up, fwd, tan_hx, tan_hy, clip_s, g):
    """Run single-pass native SAH-BVH camera visibility audit returning oracle metrics tuple."""
    np = _try_numpy()
    aud = nbvh.camera_audit(pos, fwd, right, up, tan_hx, tan_hy, g, g, 0)
    vis_rays, occ_rays = aud["hit_subject"], aud["occluded"]
    subj_rays, nr = vis_rays + occ_rays, g * g
    top_id = aud["top_occluder_obj"]
    occluders = ([{"name": occ_bvhs[top_id - 1].name, "blocked_rays": occ_rays, "blocked_pct": round(100.0 * occ_rays / max(subj_rays, 1), 2)}]
                 if (occ_rays > 0 and 1 <= top_id <= len(occ_bvhs)) else [])
    clipped, headroom_pct, height_pct = [], 0.0, 0.0
    if len(all_v):
        rel = all_v - pos[None, :]; zc, xc, yc = rel @ fwd, rel @ right, rel @ up
        if np.all(zc <= clip_s): clipped = ["LEFT", "RIGHT", "TOP", "BOTTOM"]
        else:
            vz = np.maximum(zc, 1e-4); nx, ny = xc / (vz * tan_hx), yc / (vz * tan_hy)
            clipped = [lbl for cond, lbl in ((float(nx.min()) < -1.0, "LEFT"), (float(nx.max()) > 1.0, "RIGHT"), (float(ny.max()) > 1.0, "TOP"), (float(ny.min()) < -1.0, "BOTTOM")) if cond]
            headroom_pct, height_pct = round(((1.0 - float(ny.max())) * 0.5) * 100.0, 2), round(((float(ny.max()) - float(ny.min())) * 0.5) * 100.0, 2)
    cov_pct, vis_pct = round(100.0 * vis_rays / nr, 2), (round(100.0 * vis_rays / subj_rays, 2) if subj_rays else 0.0)
    ok = (not clipped) and (vis_pct >= 80.0) and (vis_rays > 0) and (headroom_pct >= 0.0)
    return cov_pct, vis_pct, height_pct, occluders, clipped, headroom_pct, ok
