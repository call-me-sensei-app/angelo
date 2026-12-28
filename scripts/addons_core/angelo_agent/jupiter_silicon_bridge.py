# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes bridge for Angelo v4.0.0 JUPITER-01..09 Silicon C++17/Metal/CUDA engines (NO_NUMPY_OK).

Reuses ``mars_silicon_bridge``'s 3-OS release-bundle loader (macOS/Windows/Linux) and binds
``angelo_jupiter_render_api.h`` + ``angelo_jupiter_geom_api.h`` with ``hasattr()`` guards so
partial/host builds never crash and degrade cleanly to pure-Python/NumPy parity fallbacks.
"""

import ctypes

from . import mars_silicon_bridge as _msb

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u64_p = ctypes.POINTER(ctypes.c_uint64)
_c_f32_3 = ctypes.c_float * 3
_c_f32_4 = ctypes.c_float * 4
_c_f32_16 = ctypes.c_float * 16
_c_i32_16 = ctypes.c_int32 * 16

BACKEND_CODES = _msb.BACKEND_CODES
BACKEND_NAMES = _msb.BACKEND_NAMES

JSSA_OPCODES = {
    "const": 0, "mov": 1,
    "add": 10, "sub": 11, "mul": 12, "div": 13, "fma": 14, "pow": 15, "min": 16, "max": 17,
    "neg": 20, "abs": 21, "sin": 22, "cos": 23, "sqrt": 24, "exp": 25, "log": 26, "floor": 27, "clamp01": 28,
    "noise2d": 30, "fbm2d": 31,
}

_RENDER_SYMS = (
    "angelo_jupiter_photon_adjoint_eval", "angelo_jupiter_photon_adjoint_optimize",
    "angelo_jupiter_nrc_create", "angelo_jupiter_nrc_destroy", "angelo_jupiter_nrc_reset",
    "angelo_jupiter_nrc_train_batch", "angelo_jupiter_nrc_query_batch", "angelo_jupiter_restir_spatial_reuse",
    "angelo_jupiter_mesh_to_surfels", "angelo_jupiter_splat_lod_cut",
    "angelo_jupiter_splat_render", "angelo_jupiter_surfels_to_sdf",
)
_GEOM_SYMS = (
    "angelo_jupiter_nanite_build_dag", "angelo_jupiter_nanite_destroy", "angelo_jupiter_nanite_select_cut",
    "angelo_jupiter_jit_compile", "angelo_jupiter_jit_eval", "angelo_jupiter_jit_release", "angelo_jupiter_jit_stats",
    "angelo_jupiter_retopo_field_quad", "angelo_jupiter_uv_abfpp",
    "angelo_jupiter_diff_xpbd_step_adjoint", "angelo_jupiter_grammar_apply_bitmask",
    "angelo_jupiter_pointcloud_segment",
)


class SurfelC(ctypes.Structure):
    _fields_ = [
        ("pos", ctypes.c_float * 3), ("normal", ctypes.c_float * 3), ("scale", ctypes.c_float * 2),
        ("albedo", ctypes.c_float * 3), ("roughness", ctypes.c_float), ("metallic", ctypes.c_float),
        ("opacity", ctypes.c_float), ("area", ctypes.c_float), ("pad", ctypes.c_float),
    ]


class NaniteStatsC(ctypes.Structure):
    _fields_ = [
        ("num_levels", ctypes.c_int32), ("num_clusters", ctypes.c_int32), ("num_groups", ctypes.c_int32),
        ("total_leaf_tris", ctypes.c_int32), ("total_dag_tris", ctypes.c_int32), ("max_error", ctypes.c_float),
    ]


class SsaInstrC(ctypes.Structure):
    _fields_ = [
        ("op", ctypes.c_int32), ("dst", ctypes.c_int32), ("a", ctypes.c_int32),
        ("b", ctypes.c_int32), ("c", ctypes.c_int32), ("imm", ctypes.c_float),
    ]


_CONFIGURED_ID = 0


def _vec3(v):
    return _c_f32_3(float(v[0]), float(v[1]), float(v[2]))


def _bcode(b):
    return _msb._backend_code(b)


def _configure(lib):
    global _CONFIGURED_ID
    if id(lib) == _CONFIGURED_ID:
        return lib
    c32, c64, cu32, cf32 = ctypes.c_int32, ctypes.c_int64, ctypes.c_uint32, ctypes.c_float
    surfel_p = ctypes.POINTER(SurfelC)
    protos = (
        ("angelo_jupiter_photon_adjoint_eval", [_c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, c32, _c_f32_p, c32, cu32, _c_f32_p, _c_f32_p, _c_f32_p, c32], c32),
        ("angelo_jupiter_photon_adjoint_optimize", [_c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, c32, _c_f32_p, _c_i32_p, c32, cf32, c32, cu32, _c_f32_p, _c_f32_p, _c_f32_p, c32], c32),
        ("angelo_jupiter_nrc_create", [_c_f32_p, _c_f32_p, c32, c32, c32, cu32], c64),
        ("angelo_jupiter_nrc_destroy", [c64], c32),
        ("angelo_jupiter_nrc_reset", [c64, cu32], c32),
        ("angelo_jupiter_nrc_train_batch", [c64, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, c32, cf32, _c_f32_p, c32], c32),
        ("angelo_jupiter_nrc_query_batch", [c64, _c_f32_p, _c_f32_p, _c_f32_p, c32, _c_f32_p, c32], c32),
        ("angelo_jupiter_restir_spatial_reuse", [_c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, c32, c32, c32, c32, cu32, _c_f32_p, _c_f32_p, c32], c32),
        ("angelo_jupiter_mesh_to_surfels", [_c_f32_p, c32, _c_i32_p, c32, _c_f32_p, cf32, cf32, c32, cu32, surfel_p, c32], c32),
        ("angelo_jupiter_splat_lod_cut", [surfel_p, c32, _c_f32_p, cf32, c32, surfel_p, c32], c32),
        ("angelo_jupiter_splat_render", [surfel_p, c32, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, cf32, cf32, _c_f32_p, _c_f32_p, _c_f32_p, c32, c32, _c_f32_p, _c_f32_p, c32], c32),
        ("angelo_jupiter_surfels_to_sdf", [surfel_p, c32, _c_f32_p, _c_f32_p, c32, c32, c32, _c_f32_p, c32], c32),
        ("angelo_jupiter_nanite_build_dag", [_c_f32_p, c32, _c_i32_p, c32, c32, ctypes.POINTER(NaniteStatsC)], c64),
        ("angelo_jupiter_nanite_destroy", [c64], c32),
        ("angelo_jupiter_nanite_select_cut", [c64, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, cf32, cf32, c32, cf32, c32, c32, _c_f32_p, _c_i32_p, _c_i32_p, _c_i32_p, _c_i32_p, c32], c32),
        ("angelo_jupiter_jit_compile", [ctypes.POINTER(SsaInstrC), c32, c32, c32, c32, c32, _c_i32_p, _c_i32_p], c64),
        ("angelo_jupiter_jit_eval", [c64, _c_f32_p, c32, c32, cf32, cf32, cf32, cf32, _c_f32_p], c32),
        ("angelo_jupiter_jit_release", [c64], c32),
        ("angelo_jupiter_jit_stats", [_c_i32_p, _c_i32_p, _c_i32_p, _c_i32_p], None),
        ("angelo_jupiter_retopo_field_quad", [_c_f32_p, c32, _c_i32_p, c32, cf32, cf32, c32, c32, c32, _c_f32_p, _c_i32_p, _c_i32_p, _c_i32_p, _c_f32_p, c32], c32),
        ("angelo_jupiter_uv_abfpp", [_c_f32_p, c32, _c_i32_p, c32, c32, _c_f32_p, _c_f32_p, _c_f32_p], c32),
        ("angelo_jupiter_diff_xpbd_step_adjoint", [_c_f32_p, _c_f32_p, c32, _c_i32_p, _c_f32_p, c32, cf32, cf32, cf32, cf32, cf32, c32, c32, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, _c_f32_p, c32], c32),
        ("angelo_jupiter_grammar_apply_bitmask", [_c_f32_p, c32, _c_u64_p, c32], c32),
        ("angelo_jupiter_pointcloud_segment", [_c_f32_p, c32, cf32, cf32, c32, cu32, _c_i32_p, _c_f32_p], c32),
    )
    for name, argtypes, restype in protos:
        if (fn := getattr(lib, name, None)) is not None:
            fn.argtypes, fn.restype = argtypes, restype
    _CONFIGURED_ID = id(lib)
    return lib


def get_lib():
    """Return configured native ``bf_intern_angelo_gpu_sim`` CDLL handle, or None."""
    lib = _msb._load_library()
    return _configure(lib) if lib is not None else None


def reset_cache():
    """Reset both Mars and Jupiter cached library handles (e.g., when switching ``ANGELO_GPU_SIM_LIB``)."""
    global _CONFIGURED_ID
    _CONFIGURED_ID = 0
    _msb.reset_cache()


def jupiter_capabilities():
    """Report live cross-platform Jupiter Silicon availability without raising."""
    lib = get_lib()
    base = _msb.silicon_capabilities()
    if lib is None:
        return {
            "available": False, "render_ready": False, "geom_ready": False,
            "metal_jit_ready": False, "nvrtc_jit_ready": False,
            "backend_name": "UNAVAILABLE", "path": "",
        }
    render_ready = all(hasattr(lib, s) for s in _RENDER_SYMS)
    geom_ready = all(hasattr(lib, s) for s in _GEOM_SYMS)
    ck, ch, mj, nj = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0)
    if hasattr(lib, "angelo_jupiter_jit_stats"):
        lib.angelo_jupiter_jit_stats(ctypes.byref(ck), ctypes.byref(ch), ctypes.byref(mj), ctypes.byref(nj))
    return {
        "available": bool(render_ready or geom_ready),
        "render_ready": render_ready,
        "geom_ready": geom_ready,
        "jit_cached_kernels": int(ck.value),
        "jit_cache_hits": int(ch.value),
        "metal_jit_ready": bool(mj.value),
        "nvrtc_jit_ready": bool(nj.value),
        "backend_name": str(base.get("backend_name") or "CPU"),
        "unified_memory": bool(base.get("unified_memory")),
        "path": str(base.get("lib_path") or base.get("path") or ""),
    }


def jupiter_readiness(environ=None):
    """Compact readiness block for ``system_readiness.components_readiness`` (NO_NUMPY_OK)."""
    from . import perf_flags
    flags = {k: v for k, v in perf_flags.snapshot(environ=environ).items() if k.startswith("ANGELO_JUPITER_")}
    probe_err = ""
    try:
        js = jupiter_capabilities() or {}
    except Exception as exc:  # noqa: BLE001
        js, probe_err = {"available": False, "backend_name": "UNAVAILABLE"}, str(exc)
    keys = ("available", "render_ready", "geom_ready", "metal_jit_ready", "nvrtc_jit_ready", "backend_name", "unified_memory")
    out = {"enabled_count": sum(1 for v in flags.values() if v), "total_flags": len(flags), "flags": flags,
           "jupiter_silicon": {k: js.get(k) for k in keys}}
    if probe_err:
        out["probe_error"] = probe_err
    return out


def _f32_arr(seq, np):
    return np.ascontiguousarray(seq, dtype=np.float32)


def _i32_arr(seq, np):
    return np.ascontiguousarray(seq, dtype=np.int32)


def photon_adjoint_eval(pos_xyz, nrm_xyz, view_xyz, mask, target_rgb, params, *, spp=1, seed=42, backend="AUTO"):
    lib, np = get_lib(), _msb._try_numpy()
    if lib is None or np is None or not hasattr(lib, "angelo_jupiter_photon_adjoint_eval"):
        return None
    p = _f32_arr(pos_xyz, np).reshape(-1, 3)
    n = _f32_arr(nrm_xyz, np).reshape(-1, 3)
    v = _f32_arr(view_xyz, np).reshape(-1, 3)
    m = _f32_arr(mask, np).reshape(-1)
    num = int(p.shape[0])
    if num <= 0 or n.shape[0] != num or v.shape[0] != num or m.shape[0] != num:
        return None
    t = _f32_arr(target_rgb, np).reshape(-1, 3) if target_rgb is not None else None
    if t is not None and t.shape[0] != num:
        return None
    pr = _f32_arr(params, np).reshape(16)
    out_rgb = np.empty((num, 3), dtype=np.float32)
    out_loss = ctypes.c_float(0.0)
    out_grads = np.zeros(16, dtype=np.float32)
    rc = lib.angelo_jupiter_photon_adjoint_eval(
        _msb._f32_ptr(p), _msb._f32_ptr(n), _msb._f32_ptr(v), _msb._f32_ptr(m),
        _msb._f32_ptr(t) if t is not None else _c_f32_p(), num, _msb._f32_ptr(pr),
        int(spp), int(seed) & 0xFFFFFFFF, _msb._f32_ptr(out_rgb),
        ctypes.byref(out_loss), _msb._f32_ptr(out_grads), _bcode(backend),
    )
    if rc < 0:
        return None
    return {"rendered_rgb": out_rgb, "loss": float(out_loss.value), "grads": out_grads, "backend": BACKEND_NAMES.get(rc, "CPU")}


def photon_adjoint_optimize(pos_xyz, nrm_xyz, view_xyz, mask, target_rgb, init_params, optimize_mask=None, *, steps=40, lr=0.05, spp=1, seed=42, backend="AUTO"):
    lib, np = get_lib(), _msb._try_numpy()
    if lib is None or np is None or not hasattr(lib, "angelo_jupiter_photon_adjoint_optimize"):
        return None
    p = _f32_arr(pos_xyz, np).reshape(-1, 3)
    n = _f32_arr(nrm_xyz, np).reshape(-1, 3)
    v = _f32_arr(view_xyz, np).reshape(-1, 3)
    m = _f32_arr(mask, np).reshape(-1)
    t = _f32_arr(target_rgb, np).reshape(-1, 3)
    num = int(p.shape[0])
    if num <= 0 or n.shape[0] != num or v.shape[0] != num or m.shape[0] != num or t.shape[0] != num:
        return None
    pr = _f32_arr(init_params, np).reshape(16).copy()
    om = _i32_arr(optimize_mask if optimize_mask is not None else [1] * 16, np).reshape(16)
    out_rgb = np.empty((num, 3), dtype=np.float32)
    l0, l1 = ctypes.c_float(0.0), ctypes.c_float(0.0)
    rc = lib.angelo_jupiter_photon_adjoint_optimize(
        _msb._f32_ptr(p), _msb._f32_ptr(n), _msb._f32_ptr(v), _msb._f32_ptr(m), _msb._f32_ptr(t),
        num, _msb._f32_ptr(pr), _msb._i32_ptr(om), int(steps), float(lr), int(spp),
        int(seed) & 0xFFFFFFFF, ctypes.byref(l0), ctypes.byref(l1), _msb._f32_ptr(out_rgb), _bcode(backend),
    )
    if rc < 0:
        return None
    return {"params": pr, "initial_loss": float(l0.value), "final_loss": float(l1.value), "rendered_rgb": out_rgb, "backend": BACKEND_NAMES.get(rc, "CPU")}


def apply_grammar_bitmask_native(logits_f32, bitset_u64):
    lib, np = get_lib(), _msb._try_numpy()
    if lib is None or np is None or not hasattr(lib, "angelo_jupiter_grammar_apply_bitmask"):
        return None
    lg = np.array(logits_f32, dtype=np.float32, order="C", copy=True)
    bs = np.ascontiguousarray(bitset_u64, dtype=np.uint64)
    allowed = lib.angelo_jupiter_grammar_apply_bitmask(
        _msb._f32_ptr(lg), int(lg.size), bs.ctypes.data_as(_c_u64_p), int(bs.size),
    )
    if allowed < 0:
        return None
    return lg, int(allowed)


def pointcloud_segment_native(points_xyz, *, plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=12, seed=42):
    lib, np = get_lib(), _msb._try_numpy()
    if lib is None or np is None or not hasattr(lib, "angelo_jupiter_pointcloud_segment"):
        return None
    pts = _f32_arr(points_xyz, np).reshape(-1, 3)
    n = int(pts.shape[0])
    if n <= 0:
        return None
    labels = np.empty(n, dtype=np.int32)
    plane = _c_f32_4(0.0, 0.0, 1.0, 0.0)
    k = lib.angelo_jupiter_pointcloud_segment(
        _msb._f32_ptr(pts), n, float(plane_dist_tol), float(cluster_eps),
        int(min_cluster_pts), int(seed) & 0xFFFFFFFF, _msb._i32_ptr(labels), plane,
    )
    if k < 0:
        return None
    return {"num_clusters": int(k), "labels": labels, "ground_plane": (float(plane[0]), float(plane[1]), float(plane[2]), float(plane[3]))}
