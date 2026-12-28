# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ctypes bridge to native C++17 / Metal GPU multi-layer coupled XPBD + continuous VT/EE DAT solver.

Supports layer-order contact priorities, mass-weighted ``inner_yield``, continuous fractional pins,
per-edge anisotropic warp/weft XPBD compliance, and continuous Vertex-Triangle + Edge-Edge
self-collision with Divide-and-Truncate (DAT). Lazy-imports ``numpy`` for bare-Python safety.
"""

import ctypes

from .deformable_prism_bridge import (  # noqa: F401
    _CPrismStats,
    prism_project_available,
    prism_stats_to_dict,
    project_layer_prism_native,
    reset_prism_cache,
)

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)

BACKEND_AUTO = 0
BACKEND_METAL = 1
BACKEND_CPU = 3

_ML_LIB_TRIED = False
_ML_LIB_CACHE = None


class _CLayerDesc(ctypes.Structure):
    _fields_ = [
        ("layer_order", ctypes.c_int32),
        ("vert_offset", ctypes.c_int32),
        ("vert_count", ctypes.c_int32),
        ("edge_offset", ctypes.c_int32),
        ("edge_count", ctypes.c_int32),
        ("bend_offset", ctypes.c_int32),
        ("bend_count", ctypes.c_int32),
        ("seam_offset", ctypes.c_int32),
        ("seam_count", ctypes.c_int32),
        ("tri_offset", ctypes.c_int32),
        ("tri_count", ctypes.c_int32),
        ("thickness", ctypes.c_float),
        ("clearance", ctypes.c_float),
        ("damping", ctypes.c_float),
        ("friction_skin", ctypes.c_float),
        ("friction_cloth", ctypes.c_float),
        ("area_density", ctypes.c_float),
        ("stretch_boost", ctypes.c_float),
        ("bend_boost", ctypes.c_float),
        ("seam_alpha", ctypes.c_float),
        ("bend_alpha", ctypes.c_float),
    ]


class _CMultilayerDesc(ctypes.Structure):
    _fields_ = [
        ("num_layers", ctypes.c_int32),
        ("layers", ctypes.POINTER(_CLayerDesc)),
        ("total_verts", ctypes.c_int32),
        ("init_pos", _c_f32_p),
        ("inv_mass", _c_f32_p),
        ("pin_weights", _c_f32_p),
        ("pin_targets", _c_f32_p),
        ("cloth_mask", _c_u8_p),
        ("total_edges", ctypes.c_int32),
        ("edges", _c_i32_p),
        ("edge_rest_len", _c_f32_p),
        ("edge_alpha", _c_f32_p),
        ("total_bends", ctypes.c_int32),
        ("bends", _c_i32_p),
        ("bend_rest_len", _c_f32_p),
        ("total_seams", ctypes.c_int32),
        ("seams", _c_i32_p),
        ("seam_rest_len", _c_f32_p),
        ("total_tris", ctypes.c_int32),
        ("tris", _c_i32_p),
        ("body_bvh", ctypes.c_void_p),
        ("substeps", ctypes.c_int32),
        ("xpbd_iters", ctypes.c_int32),
        ("dt_sub", ctypes.c_float),
        ("gravity_z", ctypes.c_float),
        ("layer_gap", ctypes.c_float),
        ("convergence_eps", ctypes.c_float),
        ("enable_self_vt_ee", ctypes.c_int32),
        ("enable_dat", ctypes.c_int32),
        ("dat_gamma", ctypes.c_float),
        ("backend_pref", ctypes.c_int32),
    ]


class _CMultilayerResult(ctypes.Structure):
    _fields_ = [
        ("backend_used", ctypes.c_int32),
        ("substeps_run", ctypes.c_int32),
        ("converged", ctypes.c_int32),
        ("vt_pairs_resolved", ctypes.c_int32),
        ("ee_pairs_resolved", ctypes.c_int32),
        ("dat_truncations", ctypes.c_int32),
        ("solve_ms", ctypes.c_float),
    ]


def _f32_ptr(arr):
    if arr is None or arr.size == 0:
        return _c_f32_p()
    return arr.ctypes.data_as(_c_f32_p)


def _i32_ptr(arr):
    if arr is None or arr.size == 0:
        return _c_i32_p()
    return arr.ctypes.data_as(_c_i32_p)


def _u8_ptr(arr):
    if arr is None or arr.size == 0:
        return _c_u8_p()
    return arr.ctypes.data_as(_c_u8_p)


def _load_ml_lib():
    global _ML_LIB_TRIED, _ML_LIB_CACHE
    if _ML_LIB_TRIED:
        return _ML_LIB_CACHE
    try:
        from . import deformable_native_bridge as dnb
        lib = dnb._load_library()
    except (ImportError, OSError, RuntimeError):
        return None
    if lib is None or not hasattr(lib, "angelo_def_multilayer_solve"):
        _ML_LIB_TRIED = True
        return None
    lib.angelo_def_multilayer_solve.argtypes = [
        ctypes.POINTER(_CMultilayerDesc),
        _c_f32_p,
        ctypes.POINTER(_CMultilayerResult),
    ]
    lib.angelo_def_multilayer_solve.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_multilayer_solve_stateful_v3"):
        lib.angelo_def_multilayer_solve_stateful_v3.argtypes = [
            ctypes.POINTER(_CMultilayerDesc),
            _c_f32_p,
            _c_f32_p,
            _c_f32_p,
            _c_f32_p,
            ctypes.POINTER(_CMultilayerResult),
            ctypes.POINTER(_CPrismStats),
        ]
        lib.angelo_def_multilayer_solve_stateful_v3.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_multilayer_solve_stateful_v2"):
        lib.angelo_def_multilayer_solve_stateful_v2.argtypes = [
            ctypes.POINTER(_CMultilayerDesc),
            _c_f32_p,
            _c_f32_p,
            _c_f32_p,
            ctypes.POINTER(_CMultilayerResult),
            ctypes.POINTER(_CPrismStats),
        ]
        lib.angelo_def_multilayer_solve_stateful_v2.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_multilayer_solve_stateful"):
        lib.angelo_def_multilayer_solve_stateful.argtypes = [
            ctypes.POINTER(_CMultilayerDesc),
            _c_f32_p,
            _c_f32_p,
            _c_f32_p,
            ctypes.POINTER(_CMultilayerResult),
        ]
        lib.angelo_def_multilayer_solve_stateful.restype = ctypes.c_int32
    _ML_LIB_TRIED = True
    _ML_LIB_CACHE = lib
    return lib


def multilayer_native_available():
    """Return True iff the bundled native library exports ``angelo_def_multilayer_solve``."""
    return _load_ml_lib() is not None


def multilayer_stateful_available():
    """Return True iff the native library exports ``angelo_def_multilayer_solve_stateful``."""
    lib = _load_ml_lib()
    return lib is not None and (
        hasattr(lib, "angelo_def_multilayer_solve_stateful_v3")
        or hasattr(lib, "angelo_def_multilayer_solve_stateful_v2")
        or hasattr(lib, "angelo_def_multilayer_solve_stateful")
    )


def reset_multilayer_cache():
    """Reset cached library lookup (used by unit tests)."""
    global _ML_LIB_TRIED, _ML_LIB_CACHE
    _ML_LIB_TRIED = False
    _ML_LIB_CACHE = None
    reset_prism_cache()


def solve_multilayer_native(
    layer_states,
    body_bvh,
    *,
    substeps=24,
    xpbd_iters=5,
    dt_sub=1.0 / 180.0,
    gravity_z=9.80665,
    layer_gap_m=0.002,
    convergence_eps_m=0.00018,
    enable_self_vt_ee=True,
    enable_dat=True,
    dat_gamma=0.85,
    backend_pref=BACKEND_AUTO,
    init_velocities=None,
    return_velocities=False,
    use_explicit_pin_targets=False,
):
    """Run the native C++17 / Metal GPU multi-layer coupled XPBD + VT/EE DAT solver.

    ``layer_states`` is a list of prepared state dicts from ``cloth_multilayer_sim``.
    ``body_bvh`` is a live ``deformable_bvh_bridge.NativeBvh`` instance.
    Returns ``(positions_per_layer, stats_dict)`` or ``None`` if native solver is unavailable.
    """
    import numpy as np
    from .deformable_bvh_bridge import NativeBvh

    if body_bvh is None:
        return None
    if not isinstance(body_bvh, NativeBvh):
        raise TypeError(f"body_bvh must be a NativeBvh instance, got {type(body_bvh).__name__}")
    if not layer_states:
        return None
    lib = _load_ml_lib()
    if lib is None:
        return None
    want_stateful = (init_velocities is not None) or bool(return_velocities)
    has_stateful_v3 = hasattr(lib, "angelo_def_multilayer_solve_stateful_v3")
    has_stateful_v2 = hasattr(lib, "angelo_def_multilayer_solve_stateful_v2")
    has_stateful = has_stateful_v3 or has_stateful_v2 or hasattr(lib, "angelo_def_multilayer_solve_stateful")
    if want_stateful and not has_stateful:
        return None

    c_layers = (_CLayerDesc * len(layer_states))()
    pos_parts, invm_parts, pin_parts, cmask_parts = [], [], [], []
    edge_parts, erest_parts, ealpha_parts = [], [], []
    bend_parts, brest_parts, balpha_parts = [], [], []
    has_custom_bend_alpha = False
    seam_parts, srest_parts = [], []
    tri_parts = []
    v_off = e_off = b_off = s_off = t_off = 0
    dt_clamped = max(1e-5, min(float(dt_sub), 1.0 / 180.0))
    dt2 = dt_clamped * dt_clamped
    if init_velocities is not None and len(init_velocities) != len(layer_states):
        raise ValueError(
            "init_velocities length (%d) must match layer_states length (%d)"
            % (len(init_velocities), len(layer_states))
        )

    for idx, st in enumerate(layer_states):
        x_raw = np.asarray(st["x"], dtype=np.float64)
        if x_raw.ndim != 2 or x_raw.shape[1] != 3 or not np.all(np.isfinite(x_raw)):
            raise ValueError(f"layer {idx} 'x' must be finite (N, 3), got {x_raw.shape}")
        x = np.ascontiguousarray(x_raw, dtype=np.float32)
        nv = len(x)
        invm = np.ascontiguousarray(st["inv_mass"], dtype=np.float32).reshape(nv)
        pw = np.ascontiguousarray(st["pin_w"], dtype=np.float32).reshape(nv)
        cm = np.ascontiguousarray(st["cmask"], dtype=np.uint8).reshape(nv)
        pos_parts.append(x)
        invm_parts.append(invm)
        pin_parts.append(pw)
        cmask_parts.append(cm)

        def _checked_idx(arr_in, cols, label):
            raw_i = np.asarray(arr_in)
            if raw_i.size == 0:
                return np.zeros((0, cols), dtype=np.int32)
            if raw_i.ndim != 2 or raw_i.shape[1] != cols:
                raise ValueError(f"layer {idx} {label} must have shape (K, {cols}), got {raw_i.shape}")
            if not np.issubdtype(raw_i.dtype, np.integer) or raw_i.dtype == np.bool_:
                raise ValueError(f"layer {idx} {label} must have integer dtype, got {raw_i.dtype}")
            if int(raw_i.min()) < 0 or int(raw_i.max()) >= nv:
                raise ValueError(f"layer {idx} {label} index out of range [0, {nv})")
            return np.ascontiguousarray(raw_i, dtype=np.int32)

        ce = _checked_idx(st["cloth_edges"], 2, "cloth_edges")
        ne = len(ce)
        if ne:
            edge_parts.append(ce + v_off)
            erest_parts.append(np.ascontiguousarray(st["rest_lens"], dtype=np.float32).reshape(ne))
            ea = st.get("edge_alpha")
            if ea is not None and len(ea) == ne:
                ealpha_parts.append(np.ascontiguousarray(ea, dtype=np.float32).reshape(ne))
            else:
                a_s = float((st["phys"]["stretch_compliance"] * 0.012) / dt2)
                ealpha_parts.append(np.full(ne, a_s, dtype=np.float32))

        bp = _checked_idx(st["bend_pairs"], 2, "bend_pairs")
        nb = len(bp)
        phys = st["phys"]
        a_b = float((phys["bend_compliance"] * 0.003) / dt2)
        if nb:
            bend_parts.append(bp + v_off)
            brest_parts.append(np.ascontiguousarray(st["bend_lens"], dtype=np.float32).reshape(nb))
            ba = st.get("bend_alpha")
            if ba is not None and len(ba) == nb:
                balpha_parts.append(np.ascontiguousarray(ba, dtype=np.float32).reshape(nb))
                has_custom_bend_alpha = True
            else:
                balpha_parts.append(np.full(nb, a_b, dtype=np.float32))

        sp = _checked_idx(st["seam_pairs"], 2, "seam_pairs")
        ns = len(sp)
        if ns:
            seam_parts.append(sp + v_off)
            srest_parts.append(np.ascontiguousarray(st["seam_lens"], dtype=np.float32).reshape(ns))

        ct = _checked_idx(st["cloth_tris"], 3, "cloth_tris")
        nt = len(ct)
        if nt:
            tri_parts.append(ct + v_off)

        s_k, b_k = float(phys["stiffness"]), float(phys["bend_stiffness"])
        a_seam = float((((1.0 - float(st["layer"].seam_stiffness)) ** 2) * 0.004) / dt2)
        c_layers[idx] = _CLayerDesc(
            layer_order=int(st["layer"].layer_order),
            vert_offset=v_off, vert_count=nv,
            edge_offset=e_off, edge_count=ne,
            bend_offset=b_off, bend_count=nb,
            seam_offset=s_off, seam_count=ns,
            tri_offset=t_off, tri_count=nt,
            thickness=float(phys["thickness_m"]),
            clearance=float(st["clearance_m"]),
            damping=float(phys["damping"]),
            friction_skin=float(phys["friction_skin"]),
            friction_cloth=float(phys["friction_cloth"]),
            area_density=float(phys["area_density_kg_m2"]),
            stretch_boost=float(min(1.15, 1.0 + 0.15 * s_k)),
            bend_boost=float(min(1.15, 1.0 + 0.15 * b_k)),
            seam_alpha=a_seam,
            bend_alpha=a_b,
        )
        v_off += nv
        e_off += ne
        b_off += nb
        s_off += ns
        t_off += nt

    if v_off == 0:
        return None

    init_pos = np.ascontiguousarray(np.vstack(pos_parts), dtype=np.float32)
    inv_mass = np.ascontiguousarray(np.concatenate(invm_parts), dtype=np.float32)
    pin_w = np.ascontiguousarray(np.concatenate(pin_parts), dtype=np.float32)
    pin_targets_arr = None
    if use_explicit_pin_targets:
        pt_parts = []
        for idx, st in enumerate(layer_states):
            nv_l = len(st["x"])
            pt_raw = np.asarray(st.get("pin_targets", st["x"]), dtype=np.float64)
            if pt_raw.shape != (nv_l, 3) or not np.all(np.isfinite(pt_raw)):
                raise ValueError(f"layer {idx} pin_targets must be finite ({nv_l}, 3), got {pt_raw.shape}")
            pt_parts.append(np.ascontiguousarray(pt_raw, dtype=np.float32))
        pin_targets_arr = np.ascontiguousarray(np.vstack(pt_parts), dtype=np.float32)
    cloth_mask = np.ascontiguousarray(np.concatenate(cmask_parts), dtype=np.uint8)
    edges = np.ascontiguousarray(np.vstack(edge_parts), dtype=np.int32) if edge_parts else np.zeros((0, 2), dtype=np.int32)
    edge_rest = np.ascontiguousarray(np.concatenate(erest_parts), dtype=np.float32) if erest_parts else np.zeros(0, dtype=np.float32)
    edge_alpha = np.ascontiguousarray(np.concatenate(ealpha_parts), dtype=np.float32) if ealpha_parts else np.zeros(0, dtype=np.float32)
    bends = np.ascontiguousarray(np.vstack(bend_parts), dtype=np.int32) if bend_parts else np.zeros((0, 2), dtype=np.int32)
    bend_rest = np.ascontiguousarray(np.concatenate(brest_parts), dtype=np.float32) if brest_parts else np.zeros(0, dtype=np.float32)
    bend_alpha_arr = np.ascontiguousarray(np.concatenate(balpha_parts), dtype=np.float32) if (has_custom_bend_alpha and balpha_parts) else None
    seams = np.ascontiguousarray(np.vstack(seam_parts), dtype=np.int32) if seam_parts else np.zeros((0, 2), dtype=np.int32)
    seam_rest = np.ascontiguousarray(np.concatenate(srest_parts), dtype=np.float32) if srest_parts else np.zeros(0, dtype=np.float32)
    tris = np.ascontiguousarray(np.vstack(tri_parts), dtype=np.int32) if tri_parts else np.zeros((0, 3), dtype=np.int32)

    out_pos = np.empty_like(init_pos)
    c_desc = _CMultilayerDesc(
        num_layers=len(layer_states),
        layers=c_layers,
        total_verts=v_off,
        init_pos=_f32_ptr(init_pos),
        inv_mass=_f32_ptr(inv_mass),
        pin_weights=_f32_ptr(pin_w),
        pin_targets=_f32_ptr(pin_targets_arr) if pin_targets_arr is not None else _c_f32_p(),
        cloth_mask=_u8_ptr(cloth_mask),
        total_edges=e_off,
        edges=_i32_ptr(edges),
        edge_rest_len=_f32_ptr(edge_rest),
        edge_alpha=_f32_ptr(edge_alpha),
        total_bends=b_off,
        bends=_i32_ptr(bends),
        bend_rest_len=_f32_ptr(bend_rest),
        total_seams=s_off,
        seams=_i32_ptr(seams),
        seam_rest_len=_f32_ptr(seam_rest),
        total_tris=t_off,
        tris=_i32_ptr(tris),
        body_bvh=ctypes.c_void_p(0),
        substeps=max(0, int(substeps)),
        xpbd_iters=max(1, int(xpbd_iters)),
        dt_sub=float(dt_clamped),
        gravity_z=float(gravity_z),
        layer_gap=float(layer_gap_m),
        convergence_eps=float(convergence_eps_m),
        enable_self_vt_ee=1 if enable_self_vt_ee else 0,
        enable_dat=1 if enable_dat else 0,
        dat_gamma=float(dat_gamma),
        backend_pref=int(backend_pref),
    )
    c_res = _CMultilayerResult()
    c_prism = _CPrismStats()
    init_vel_arr = None
    out_vel = None
    if want_stateful:
        if init_velocities is not None:
            v_parts = []
            for idx, (st, v) in enumerate(zip(layer_states, init_velocities)):
                nv_l = len(st["x"])
                if v is None:
                    v_parts.append(np.zeros((nv_l, 3), dtype=np.float32))
                else:
                    vr = np.asarray(v, dtype=np.float64)
                    if vr.shape != (nv_l, 3) or not np.all(np.isfinite(vr)):
                        raise ValueError(f"layer {idx} init_vel must be finite ({nv_l}, 3), got {vr.shape}")
                    v_parts.append(np.ascontiguousarray(vr, dtype=np.float32))
            init_vel_arr = np.ascontiguousarray(np.vstack(v_parts), dtype=np.float32)
        if return_velocities:
            out_vel = np.empty_like(init_pos)

    with body_bvh._lock:
        if body_bvh._handle is None:
            raise RuntimeError("NativeBvh handle has been closed")
        c_desc.body_bvh = body_bvh._handle
        if has_stateful_v3:
            rc = lib.angelo_def_multilayer_solve_stateful_v3(
                ctypes.byref(c_desc),
                _f32_ptr(init_vel_arr) if init_vel_arr is not None else _c_f32_p(),
                _f32_ptr(bend_alpha_arr) if bend_alpha_arr is not None else _c_f32_p(),
                _f32_ptr(out_pos),
                _f32_ptr(out_vel) if out_vel is not None else _c_f32_p(),
                ctypes.byref(c_res),
                ctypes.byref(c_prism),
            )
        elif has_stateful_v2:
            rc = lib.angelo_def_multilayer_solve_stateful_v2(
                ctypes.byref(c_desc),
                _f32_ptr(init_vel_arr) if init_vel_arr is not None else _c_f32_p(),
                _f32_ptr(out_pos),
                _f32_ptr(out_vel) if out_vel is not None else _c_f32_p(),
                ctypes.byref(c_res),
                ctypes.byref(c_prism),
            )
        elif want_stateful:
            rc = lib.angelo_def_multilayer_solve_stateful(
                ctypes.byref(c_desc),
                _f32_ptr(init_vel_arr) if init_vel_arr is not None else _c_f32_p(),
                _f32_ptr(out_pos),
                _f32_ptr(out_vel) if out_vel is not None else _c_f32_p(),
                ctypes.byref(c_res),
            )
        else:
            rc = lib.angelo_def_multilayer_solve(ctypes.byref(c_desc), _f32_ptr(out_pos), ctypes.byref(c_res))
    if rc != 0:
        raise RuntimeError("Native multi-layer XPBD solver returned error code %d" % int(rc))

    slices = []
    vel_slices = [] if out_vel is not None else None
    cur = 0
    for st in layer_states:
        nv = len(st["x"])
        slices.append(out_pos[cur : cur + nv].astype(np.float64))
        if vel_slices is not None:
            vel_slices.append(out_vel[cur : cur + nv].astype(np.float64))
        cur += nv
    _ml_bmap = {1: "METAL_GPU_XPBD", 4: "CUDA_GPU_XPBD", 5: "HIP_GPU_XPBD", 6: "ONEAPI_GPU_XPBD"}
    _req_bmap = {0: "AUTO", 1: "METAL", 2: "ACCELERATE", 3: "CPU", 4: "CUDA", 5: "HIP", 6: "ONEAPI"}
    backend_name = _ml_bmap.get(int(c_res.backend_used), "NATIVE_CPU_XPBD")
    req_name = _req_bmap.get(int(backend_pref), "AUTO")
    fb_reason = ""
    if int(backend_pref) in (1, 4, 5, 6) and int(c_res.backend_used) != int(backend_pref):
        fb_reason = f"{req_name.lower()}_multilayer_unavailable_fallback_to_{backend_name.lower()}"
    elif int(backend_pref) == 0 and int(c_res.backend_used) not in (1, 4, 5, 6) and v_off >= 1024:
        fb_reason = "auto_gpu_multilayer_unavailable_fallback_to_native_cpu_xpbd"
    if bend_alpha_arr is not None and not has_stateful_v3:
        fb_reason = f"{fb_reason};multilayer_bend_alpha_unsupported" if fb_reason else "multilayer_bend_alpha_unsupported"
    stats = {
        "backend": backend_name, "backend_requested": req_name, "fallback_reason": fb_reason,
        "substeps_run": int(c_res.substeps_run), "converged": bool(c_res.converged),
        "vt_pairs_resolved": int(c_res.vt_pairs_resolved), "ee_pairs_resolved": int(c_res.ee_pairs_resolved),
        "dat_truncations": int(c_res.dat_truncations), "solve_ms": round(float(c_res.solve_ms), 3),
        "stateful_velocity_handoff": bool(want_stateful and has_stateful),
    }
    if has_stateful_v3 or has_stateful_v2:
        stats["prism"] = prism_stats_to_dict(c_prism)
    if vel_slices is not None:
        stats["velocities"] = vel_slices
    return slices, stats
