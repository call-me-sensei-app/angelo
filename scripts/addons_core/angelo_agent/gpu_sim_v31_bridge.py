# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""v3.1.0 ctypes bridge for native GPU/C++ heavy kernels in ``bf_intern_angelo_gpu_sim``.

Covers HIP/oneAPI capability telemetry, GPU buffer pool purging, end-to-end voxelization +
geodesic skinning, surface geodesic Voronoi, quad retopology field smoothing, bit-packed UV
packing, and composable procedural texture DAG nodes.
"""

import ctypes

import numpy as np

from .gpu_sim_native_bridge import BACKEND_CODES, BACKEND_NAMES, _f32_ptr, _load_library, _record_fallback

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)

PROCDAG_OP_CODES = {
    "NOISE": 0,
    "VORONOI": 1,
    "WARP": 2,
    "SLOPE_BLUR": 3,
    "LEVELS": 4,
    "HISTOGRAM_SCAN": 5,
    "BLEND": 6,
    "HEIGHT_TO_NORMAL": 7,
    "HEIGHT_TO_AO": 8,
}

PROCDAG_BLEND_CODES = {
    "MIX": 0,
    "ADD": 1,
    "MULTIPLY": 2,
    "SCREEN": 3,
    "MAX": 4,
    "MIN": 5,
    "OVERLAY": 6,
}


class _BackendInfoV2C(ctypes.Structure):
    _fields_ = [
        ("has_metal", ctypes.c_int32),
        ("has_cuda", ctypes.c_int32),
        ("has_hip", ctypes.c_int32),
        ("has_oneapi", ctypes.c_int32),
        ("recommended_backend", ctypes.c_int32),
        ("cpu_cores", ctypes.c_int32),
        ("max_threads_per_group", ctypes.c_int32),
        ("pool_bytes_cached", ctypes.c_int64),
        ("pool_buffers_cached", ctypes.c_int32),
        ("device_name", ctypes.c_char * 128),
    ]


class _VoxelizeGeodesicDescC(ctypes.Structure):
    _fields_ = [
        ("grid_res", ctypes.c_int32),
        ("num_mesh_verts", ctypes.c_int32),
        ("num_mesh_tris", ctypes.c_int32),
        ("num_bones", ctypes.c_int32),
        ("num_eval_verts", ctypes.c_int32),
        ("bind_mode", ctypes.c_int32),
        ("falloff", ctypes.c_float),
        ("heat_blend", ctypes.c_float),
        ("domain_min", ctypes.c_float * 3),
        ("voxel_size", ctypes.c_float),
    ]


class _RetopoSmoothDescC(ctypes.Structure):
    _fields_ = [
        ("num_verts", ctypes.c_int32),
        ("num_colors", ctypes.c_int32),
        ("iterations", ctypes.c_int32),
        ("mode", ctypes.c_int32),
        ("scale", ctypes.c_float),
        ("inv_scale", ctypes.c_float),
        ("damping", ctypes.c_float),
    ]


class _UvPackDescC(ctypes.Structure):
    _fields_ = [
        ("num_islands", ctypes.c_int32),
        ("total_tris", ctypes.c_int32),
        ("grid_res", ctypes.c_int32),
        ("rotation_steps", ctypes.c_int32),
        ("margin", ctypes.c_float),
        ("allow_rotate", ctypes.c_int32),
    ]


class _ProcDagOpDescC(ctypes.Structure):
    _fields_ = [
        ("op_kind", ctypes.c_int32),
        ("resolution", ctypes.c_int32),
        ("seed", ctypes.c_int32),
        ("octaves", ctypes.c_int32),
        ("blend_mode", ctypes.c_int32),
        ("scale", ctypes.c_float),
        ("param0", ctypes.c_float),
        ("param1", ctypes.c_float),
        ("param2", ctypes.c_float),
        ("param3", ctypes.c_float),
        ("param4", ctypes.c_float),
    ]


_V31_BOUND = False


def _ensure_v31_bindings(lib=None):
    global _V31_BOUND
    lib = lib or _load_library()
    if lib is None:
        return None
    if _V31_BOUND:
        return lib
    if hasattr(lib, "angelo_gpu_sim_backend_info_v2"):
        lib.angelo_gpu_sim_backend_info_v2.argtypes = [ctypes.POINTER(_BackendInfoV2C)]
        lib.angelo_gpu_sim_backend_info_v2.restype = None
    if hasattr(lib, "angelo_gpu_sim_purge_pool"):
        lib.angelo_gpu_sim_purge_pool.argtypes = []
        lib.angelo_gpu_sim_purge_pool.restype = None
    if hasattr(lib, "angelo_gpu_sim_voxelize_and_geodesic_run"):
        lib.angelo_gpu_sim_voxelize_and_geodesic_run.argtypes = [
            ctypes.POINTER(_VoxelizeGeodesicDescC), _c_f32_p, _c_i32_p,
            _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_i32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_voxelize_and_geodesic_run.restype = ctypes.c_int32
    if hasattr(lib, "angelo_gpu_sim_mesh_geodesic_voronoi"):
        lib.angelo_gpu_sim_mesh_geodesic_voronoi.argtypes = [
            ctypes.c_int32, _c_i32_p, _c_i32_p, _c_f32_p,
            ctypes.c_int32, _c_i32_p, _c_i32_p, _c_i32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_mesh_geodesic_voronoi.restype = ctypes.c_int32
    if hasattr(lib, "angelo_gpu_sim_retopo_smooth_run"):
        lib.angelo_gpu_sim_retopo_smooth_run.argtypes = [
            ctypes.POINTER(_RetopoSmoothDescC), _c_i32_p, _c_i32_p, _c_i32_p, _c_i32_p,
            _c_f32_p, _c_u8_p, _c_f32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_retopo_smooth_run.restype = ctypes.c_int32
    if hasattr(lib, "angelo_gpu_sim_uv_pack_run"):
        lib.angelo_gpu_sim_uv_pack_run.argtypes = [
            ctypes.POINTER(_UvPackDescC), _c_f32_p, _c_i32_p, _c_i32_p,
            _c_f32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_uv_pack_run.restype = ctypes.c_int32
    if hasattr(lib, "angelo_gpu_sim_proc_dag_op"):
        lib.angelo_gpu_sim_proc_dag_op.argtypes = [
            ctypes.POINTER(_ProcDagOpDescC), _c_f32_p, _c_f32_p, _c_f32_p, ctypes.c_int32,
        ]
        lib.angelo_gpu_sim_proc_dag_op.restype = ctypes.c_int32
    _V31_BOUND = True
    return lib


def query_backend_info_v2(lib, lib_path, fallback_reason):
    lib = _ensure_v31_bindings(lib)
    if lib is None or not hasattr(lib, "angelo_gpu_sim_backend_info_v2"):
        return None
    info = _BackendInfoV2C()
    lib.angelo_gpu_sim_backend_info_v2(ctypes.byref(info))
    return {
        "available": True,
        "has_metal": bool(info.has_metal),
        "has_cuda": bool(info.has_cuda),
        "has_hip": bool(info.has_hip),
        "has_oneapi": bool(info.has_oneapi),
        "recommended_backend": BACKEND_NAMES.get(int(info.recommended_backend), "CPU"),
        "cpu_cores": int(info.cpu_cores),
        "max_threads_per_group": int(info.max_threads_per_group),
        "pool_bytes_cached": int(info.pool_bytes_cached),
        "pool_buffers_cached": int(info.pool_buffers_cached),
        "device_name": info.device_name.decode("utf-8", errors="replace").strip(),
        "library_path": lib_path,
        "load_error": "",
        "fallback_reason": fallback_reason,
    }


def purge_gpu_sim_pool():
    """Immediately free idle pooled GPU scratch buffers in ``bf_intern_angelo_gpu_sim``."""
    lib = _ensure_v31_bindings()
    if lib is not None and hasattr(lib, "angelo_gpu_sim_purge_pool"):
        lib.angelo_gpu_sim_purge_pool()
        return True
    return False


def run_voxelize_and_geodesic_native(mesh_verts, mesh_tris, bone_heads, bone_tails, eval_verts,
                                     domain_min, voxel_size, grid_res, *, falloff=4.0,
                                     bind_mode="GEODESIC_VOXEL", heat_blend=0.35, backend="AUTO"):
    """End-to-end native C++/GPU interior voxelization + bone seeding + geodesic skinning."""
    lib = _ensure_v31_bindings()
    if lib is None or not hasattr(lib, "angelo_gpu_sim_voxelize_and_geodesic_run"):
        return None
    mv = np.ascontiguousarray(mesh_verts, dtype=np.float32).reshape(-1, 3)
    mt = np.ascontiguousarray(mesh_tris, dtype=np.int32).reshape(-1, 3)
    bh = np.ascontiguousarray(bone_heads, dtype=np.float32).reshape(-1, 3)
    bt = np.ascontiguousarray(bone_tails, dtype=np.float32).reshape(-1, 3)
    ev = np.ascontiguousarray(eval_verts, dtype=np.float32).reshape(-1, 3)
    nb, nv = int(bh.shape[0]), int(ev.shape[0])
    if (nb <= 0 or nb != int(bt.shape[0]) or nv <= 0 or len(mv) < 3 or len(mt) < 1 or
            int(mt.min()) < 0 or int(mt.max()) >= int(mv.shape[0]) or
            not (np.all(np.isfinite(mv)) and np.all(np.isfinite(bh)) and np.all(np.isfinite(bt)) and np.all(np.isfinite(ev)))):
        return None
    weights = np.zeros((nv, nb), dtype=np.float32)
    solid_cnt = ctypes.c_int32(0)
    desc = _VoxelizeGeodesicDescC(
        grid_res=int(grid_res), num_mesh_verts=int(mv.shape[0]), num_mesh_tris=int(mt.shape[0]),
        num_bones=nb, num_eval_verts=nv, bind_mode=1 if str(bind_mode).upper() == "HYBRID_HEAT" else 0,
        falloff=float(falloff), heat_blend=float(heat_blend),
        domain_min=(ctypes.c_float * 3)(float(domain_min[0]), float(domain_min[1]), float(domain_min[2])),
        voxel_size=float(voxel_size),
    )
    rc = lib.angelo_gpu_sim_voxelize_and_geodesic_run(
        ctypes.byref(desc), _f32_ptr(mv), mt.ctypes.data_as(_c_i32_p),
        _f32_ptr(bh), _f32_ptr(bt), _f32_ptr(ev), _f32_ptr(weights),
        ctypes.byref(solid_cnt), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("voxelize_geodesic", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("voxelize_geodesic", backend, actual=used)
    return weights, int(solid_cnt.value), used


def run_mesh_geodesic_voronoi_native(csr_row_ptr, csr_nbrs, csr_weights, seed_verts,
                                     seed_labels=None, backend="AUTO"):
    """Multi-source weighted surface mesh Dijkstra/Voronoi labels & distances in native C++."""
    lib = _ensure_v31_bindings()
    if lib is None or not hasattr(lib, "angelo_gpu_sim_mesh_geodesic_voronoi"):
        return None
    row = np.ascontiguousarray(csr_row_ptr, dtype=np.int32).ravel()
    nbr = np.ascontiguousarray(csr_nbrs, dtype=np.int32).ravel()
    wts = np.ascontiguousarray(csr_weights, dtype=np.float32).ravel()
    sv = np.ascontiguousarray(seed_verts, dtype=np.int32).ravel()
    sl = np.ascontiguousarray(seed_labels, dtype=np.int32).ravel() if seed_labels is not None else None
    nv = int(len(row) - 1)
    out_lbl = np.full(nv, -1, dtype=np.int32)
    out_dist = np.full(nv, 1e20, dtype=np.float32)
    rc = lib.angelo_gpu_sim_mesh_geodesic_voronoi(
        nv, row.ctypes.data_as(_c_i32_p), nbr.ctypes.data_as(_c_i32_p), _f32_ptr(wts),
        int(len(sv)), sv.ctypes.data_as(_c_i32_p),
        sl.ctypes.data_as(_c_i32_p) if sl is not None else _c_i32_p(),
        out_lbl.ctypes.data_as(_c_i32_p), _f32_ptr(out_dist),
        BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        return None
    return out_lbl, out_dist, BACKEND_NAMES.get(int(rc), "CPU")


def run_retopo_smooth_native(csr_row_ptr, csr_nbrs, color_offsets, color_verts, normals,
                             orient, pos=None, *, fixed_mask=None, mode="ORIENTATION",
                             iterations=6, scale=0.05, damping=0.8, backend="AUTO"):
    """Graph-colored 4-RoSy orientation or extrinsic position smoothing on Metal/CUDA/HIP/oneAPI/CPU."""
    lib = _ensure_v31_bindings()
    if lib is None or not hasattr(lib, "angelo_gpu_sim_retopo_smooth_run"):
        return None
    row = np.ascontiguousarray(csr_row_ptr, dtype=np.int32).ravel()
    nbr = np.ascontiguousarray(csr_nbrs, dtype=np.int32).ravel()
    coff = np.ascontiguousarray(color_offsets, dtype=np.int32).ravel()
    cvert = np.ascontiguousarray(color_verts, dtype=np.int32).ravel()
    nrm = np.ascontiguousarray(normals, dtype=np.float32).reshape(-1, 3)
    ori = np.ascontiguousarray(orient, dtype=np.float32).reshape(-1, 3).copy()
    is_pos = str(mode).upper().startswith("POS")
    p_arr = np.ascontiguousarray(pos, dtype=np.float32).reshape(-1, 3).copy() if is_pos else None
    fmask = np.ascontiguousarray(fixed_mask, dtype=np.uint8).ravel() if fixed_mask is not None else None
    nv = int(nrm.shape[0])
    sc = max(1e-6, float(scale))
    desc = _RetopoSmoothDescC(
        num_verts=nv, num_colors=int(len(coff) - 1), iterations=int(iterations),
        mode=1 if is_pos else 0, scale=sc, inv_scale=1.0 / sc, damping=float(damping),
    )
    rc = lib.angelo_gpu_sim_retopo_smooth_run(
        ctypes.byref(desc), row.ctypes.data_as(_c_i32_p), nbr.ctypes.data_as(_c_i32_p),
        coff.ctypes.data_as(_c_i32_p), cvert.ctypes.data_as(_c_i32_p),
        _f32_ptr(nrm), fmask.ctypes.data_as(_c_u8_p) if fmask is not None else _c_u8_p(),
        _f32_ptr(ori), _f32_ptr(p_arr) if p_arr is not None else _c_f32_p(),
        BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("retopo_smooth", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("retopo_smooth", backend, actual=used)
    return (p_arr if is_pos else ori), used


def run_uv_pack_native(uv_tris, island_tri_offsets, *, island_order=None, grid_res=256,
                       rotation_steps=4, margin=0.01, allow_rotate=True, backend="AUTO"):
    """Bit-packed occupancy-grid multi-angle UV island packer on Metal/CUDA/HIP/oneAPI/CPU."""
    lib = _ensure_v31_bindings()
    if lib is None or not hasattr(lib, "angelo_gpu_sim_uv_pack_run"):
        return None
    tris = np.ascontiguousarray(uv_tris, dtype=np.float32).reshape(-1, 6)
    offs = np.ascontiguousarray(island_tri_offsets, dtype=np.int32).ravel()
    ni = int(len(offs) - 1)
    if ni <= 0 or len(tris) <= 0:
        return None
    ord_arr = np.ascontiguousarray(island_order, dtype=np.int32).ravel() if island_order is not None else None
    xforms = np.zeros((ni, 4), dtype=np.float32)
    eff = ctypes.c_float(0.0)
    desc = _UvPackDescC(
        num_islands=ni, total_tris=int(tris.shape[0]), grid_res=int(grid_res),
        rotation_steps=int(rotation_steps), margin=float(margin), allow_rotate=1 if allow_rotate else 0,
    )
    rc = lib.angelo_gpu_sim_uv_pack_run(
        ctypes.byref(desc), _f32_ptr(tris), offs.ctypes.data_as(_c_i32_p),
        ord_arr.ctypes.data_as(_c_i32_p) if ord_arr is not None else _c_i32_p(),
        _f32_ptr(xforms), ctypes.byref(eff), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback("uv_pack", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback("uv_pack", backend, actual=used)
    return xforms, float(eff.value), used


def run_proc_dag_op_native(op_name, res, *, in_a=None, in_b=None, seed=17, octaves=4,
                           blend_mode="MIX", scale=6.0, param0=0.0, param1=0.0,
                           param2=0.0, param3=0.0, param4=1.0, backend="AUTO"):
    """Evaluate a composable procedural texture DAG node natively on Metal/CUDA/HIP/oneAPI/CPU."""
    lib = _ensure_v31_bindings()
    op_code = PROCDAG_OP_CODES.get(str(op_name).upper())
    if lib is None or op_code is None or not hasattr(lib, "angelo_gpu_sim_proc_dag_op"):
        return None
    r = int(res)
    if r < 16 or r > 4096:
        return None
    a = np.ascontiguousarray(in_a, dtype=np.float32) if in_a is not None else None
    b = np.ascontiguousarray(in_b, dtype=np.float32) if in_b is not None else None
    if (a is not None and int(a.size) != r * r) or (b is not None and int(b.size) != r * r):
        return None
    if op_code in (2, 3) and (a is None or b is None):
        return None
    if op_code in (4, 5, 7, 8) and a is None:
        return None
    out = np.empty((r, r, 3), dtype=np.float32) if op_code == 7 else np.empty((r, r), dtype=np.float32)
    desc = _ProcDagOpDescC(
        op_kind=op_code, resolution=r, seed=int(seed), octaves=int(octaves),
        blend_mode=PROCDAG_BLEND_CODES.get(str(blend_mode).upper(), 0),
        scale=float(scale), param0=float(param0), param1=float(param1),
        param2=float(param2), param3=float(param3), param4=float(param4),
    )
    rc = lib.angelo_gpu_sim_proc_dag_op(
        ctypes.byref(desc),
        _f32_ptr(a) if a is not None else _c_f32_p(),
        _f32_ptr(b) if b is not None else _c_f32_p(),
        _f32_ptr(out), BACKEND_CODES.get(str(backend).upper(), 0),
    )
    if rc <= 0:
        _record_fallback(f"proc_dag_{op_name}", backend, rc=rc)
        return None
    used = BACKEND_NAMES.get(int(rc), "CPU")
    _record_fallback(f"proc_dag_{op_name}", backend, actual=used)
    return out, used
