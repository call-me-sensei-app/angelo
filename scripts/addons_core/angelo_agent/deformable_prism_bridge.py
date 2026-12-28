# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone ctypes bridge to v4.0.0 exact directional tri-vs-tri prism witness projection.

Lazy-imports ``numpy`` so pure-Python callers and bare-Python governance gates remain dependency-free
(``NO_NUMPY_OK``). Validates typed ``NativeBvh`` ownership, exact array shapes, finite values,
non-zero escape directions, and integer bounds before crossing the C ABI boundary.
"""

import ctypes
import math

_c_f32_p = ctypes.POINTER(ctypes.c_float)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)

_PRISM_LIB_TRIED = False
_PRISM_LIB_CACHE = None


class _CPrismStats(ctypes.Structure):
    _fields_ = [
        ("passes_run", ctypes.c_int32),
        ("point_witnesses", ctypes.c_int32),
        ("edge_witnesses", ctypes.c_int32),
        ("moved_verts", ctypes.c_int32),
        ("blocked_verts", ctypes.c_int32),
        ("limited_verts", ctypes.c_int32),
        ("degenerate_faces", ctypes.c_int32),
        ("unsupported_faces", ctypes.c_int32),
        ("remaining_intersections", ctypes.c_int32),
        ("failed_layers", ctypes.c_int32),
        ("ran", ctypes.c_int32),
        ("max_push_m", ctypes.c_float),
        ("max_demand_m", ctypes.c_float),
        ("max_residual_m", ctypes.c_float),
    ]


def prism_stats_to_dict(st_c):
    """Convert an ``_CPrismStats`` ctypes struct to a plain Python telemetry dict."""
    ran = bool(st_c.ran)
    failed = int(st_c.failed_layers)
    status = "FAILED" if failed > 0 else ("COMPLETED" if ran else "SKIPPED")
    return {
        "status": status,
        "ran": ran,
        "failed_layers": failed,
        "passes_run": int(st_c.passes_run),
        "point_witnesses": int(st_c.point_witnesses),
        "edge_witnesses": int(st_c.edge_witnesses),
        "moved_verts": int(st_c.moved_verts),
        "blocked_verts": int(st_c.blocked_verts),
        "limited_verts": int(st_c.limited_verts),
        "degenerate_faces": int(st_c.degenerate_faces),
        "unsupported_faces": int(st_c.unsupported_faces),
        "remaining_intersections": int(st_c.remaining_intersections),
        "max_push_m": float(st_c.max_push_m),
        "max_demand_m": float(st_c.max_demand_m),
        "max_residual_m": float(st_c.max_residual_m),
    }


def _f32_ptr(arr):
    if arr is None or arr.size == 0:
        return _c_f32_p()
    return arr.ctypes.data_as(_c_f32_p)


def _i32_ptr(arr):
    if arr is None or arr.size == 0:
        return _c_i32_p()
    return arr.ctypes.data_as(_c_i32_p)


def _load_prism_lib():
    global _PRISM_LIB_TRIED, _PRISM_LIB_CACHE
    if _PRISM_LIB_TRIED:
        return _PRISM_LIB_CACHE
    try:
        from . import deformable_native_bridge as dnb
        lib = dnb._load_library()
    except (ImportError, OSError, RuntimeError):
        return None
    if lib is None:
        _PRISM_LIB_TRIED = True
        return None
    if hasattr(lib, "angelo_def_layer_prism_project_v2"):
        lib.angelo_def_layer_prism_project_v2.argtypes = [
            ctypes.c_void_p, _c_f32_p, _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32,
            _c_f32_p, _c_f32_p, _c_i32_p,
            ctypes.c_float, ctypes.c_float, ctypes.c_float,
            ctypes.c_int32, ctypes.c_int32, _c_f32_p, ctypes.POINTER(_CPrismStats),
        ]
        lib.angelo_def_layer_prism_project_v2.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_layer_prism_project"):
        lib.angelo_def_layer_prism_project.argtypes = [
            ctypes.c_void_p, _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32,
            _c_f32_p, _c_f32_p, _c_i32_p,
            ctypes.c_float, ctypes.c_float, ctypes.c_float,
            ctypes.c_int32, ctypes.c_int32, _c_f32_p, ctypes.POINTER(_CPrismStats),
        ]
        lib.angelo_def_layer_prism_project.restype = ctypes.c_int32
    if hasattr(lib, "angelo_def_layer_unsigned_clearance_scan"):
        lib.angelo_def_layer_unsigned_clearance_scan.argtypes = [
            ctypes.c_void_p, _c_f32_p, ctypes.c_int32, _c_i32_p, ctypes.c_int32,
            ctypes.c_float, ctypes.POINTER(_CPrismStats),
        ]
        lib.angelo_def_layer_unsigned_clearance_scan.restype = ctypes.c_int32
    _PRISM_LIB_TRIED = True
    _PRISM_LIB_CACHE = lib
    return lib


def reset_prism_cache():
    """Reset cached library lookup (used by unit tests)."""
    global _PRISM_LIB_TRIED, _PRISM_LIB_CACHE
    _PRISM_LIB_TRIED = False
    _PRISM_LIB_CACHE = None


def prism_project_available():
    """Return True iff the native library exports the directional prism projection ABI."""
    lib = _load_prism_lib()
    return lib is not None and (
        hasattr(lib, "angelo_def_layer_prism_project_v2")
        or hasattr(lib, "angelo_def_layer_prism_project")
    )


def _check_int_param(value, lo, hi, name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer in [{lo}, {hi}], got {value!r}")
    if value < lo or value > hi:
        raise ValueError(f"{name} ({value}) must be in [{lo}, {hi}]")
    return value


def _check_float_param(value, lo, hi, name, *, strict_lo=False):
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if (val <= lo if strict_lo else val < lo) or val > hi:
        op = ">" if strict_lo else ">="
        raise ValueError(f"{name} ({val}) must satisfy {op} {lo} and <= {hi}")
    return val


def _validate_int_indices(arr, expected_shape, upper_bound, name):
    import numpy as np

    raw = np.asarray(arr)
    if raw.shape != expected_shape:
        raise ValueError(f"{name} must have shape {expected_shape}, got {raw.shape}")
    if raw.size == 0:
        return np.zeros(expected_shape, dtype=np.int32)
    if not np.issubdtype(raw.dtype, np.integer) or raw.dtype == np.bool_:
        raise ValueError(f"{name} must have integer dtype, got {raw.dtype}")
    lo, hi = int(raw.min()), int(raw.max())
    if lo < 0 or hi >= upper_bound:
        raise ValueError(f"{name} indices [{lo}, {hi}] out of range [0, {upper_bound})")
    return np.ascontiguousarray(raw, dtype=np.int32)


def project_layer_prism_native(
    inner_bvh,
    outer_verts,
    outer_tris,
    escape_dirs,
    *,
    inner_dirs=None,
    movable_weights=None,
    weld_rep=None,
    gap_m=0.0025,
    search_m=0.04,
    slope=0.35,
    max_passes=2,
    smooth_iters=3,
):
    """Exact directional tri-vs-tri prism witness projection with barycentric bounded clearance.

    Requires a live ``deformable_bvh_bridge.NativeBvh`` instance for ``inner_bvh`` (rejects
    incompatible handle types such as ``NativeBvh4``). When ``inner_dirs`` is supplied, inner
    triangles facing away from the outer escape direction (``dot < 0.35``) are rejected to prevent
    opposite-side / underarm false pushes.
    """
    import numpy as np
    from .deformable_bvh_bridge import NativeBvh

    if inner_bvh is None:
        return None
    if not isinstance(inner_bvh, NativeBvh):
        raise TypeError(f"inner_bvh must be a NativeBvh instance, got {type(inner_bvh).__name__}")
    lib = _load_prism_lib()
    if lib is None or not prism_project_available():
        return None

    gap_f = _check_float_param(gap_m, 0.0, 0.25, "gap_m")
    search_f = _check_float_param(search_m, 0.0, 1.0, "search_m", strict_lo=True)
    slope_f = _check_float_param(slope, 0.0, 10.0, "slope")
    passes_i = _check_int_param(max_passes, 1, 16, "max_passes")
    smooth_i = _check_int_param(smooth_iters, 0, 32, "smooth_iters")

    v_raw = np.asarray(outer_verts, dtype=np.float64)
    if v_raw.ndim != 2 or v_raw.shape[1] != 3:
        raise ValueError(f"outer_verts must have shape (N, 3), got {v_raw.shape}")
    nv = int(v_raw.shape[0])

    d_raw = np.asarray(escape_dirs, dtype=np.float64)
    if d_raw.shape != (nv, 3):
        raise ValueError(f"escape_dirs must have shape ({nv}, 3), got {d_raw.shape}")

    t_raw = np.asarray(outer_tris)
    if t_raw.ndim != 2 or t_raw.shape[1] != 3:
        raise ValueError(f"outer_tris must have shape (T, 3), got {t_raw.shape}")
    nt = int(t_raw.shape[0])

    if nv == 0 or nt == 0:
        return v_raw.copy(), prism_stats_to_dict(_CPrismStats())

    if not (np.all(np.isfinite(v_raw)) and np.all(np.isfinite(d_raw))):
        raise ValueError("project_layer_prism_native received non-finite vertices or escape_dirs")
    if np.any(np.einsum("ij,ij->i", d_raw, d_raw) <= 1e-12):
        raise ValueError("escape_dirs must be non-zero vectors for every outer vertex")

    t_arr = _validate_int_indices(t_raw, (nt, 3), nv, "outer_tris")
    v_arr = np.ascontiguousarray(v_raw, dtype=np.float32)
    d_arr = np.ascontiguousarray(d_raw, dtype=np.float32)

    mw_arr = None
    if movable_weights is not None:
        mw_raw = np.asarray(movable_weights, dtype=np.float64)
        if mw_raw.shape != (nv,):
            raise ValueError(f"movable_weights must have shape ({nv},), got {mw_raw.shape}")
        if not np.all(np.isfinite(mw_raw)) or float(mw_raw.min()) < 0.0 or float(mw_raw.max()) > 1.0:
            raise ValueError("movable_weights must be finite values in [0.0, 1.0]")
        mw_arr = np.ascontiguousarray(mw_raw, dtype=np.float32)

    wr_arr = None
    if weld_rep is not None:
        wr_arr = _validate_int_indices(weld_rep, (nv,), nv, "weld_rep")
        if np.any(wr_arr[wr_arr] != wr_arr):
            raise ValueError("weld_rep representatives must satisfy weld_rep[weld_rep[i]] == weld_rep[i]")

    id_arr = None
    if inner_dirs is not None:
        id_raw = np.asarray(inner_dirs, dtype=np.float64)
        if id_raw.shape != (inner_bvh.num_verts, 3):
            raise ValueError(f"inner_dirs must have shape ({inner_bvh.num_verts}, 3), got {id_raw.shape}")
        if not np.all(np.isfinite(id_raw)):
            raise ValueError("inner_dirs contains non-finite values")
        if np.any(np.einsum("ij,ij->i", id_raw, id_raw) <= 1e-12):
            raise ValueError("inner_dirs must be non-zero vectors for every inner vertex")
        id_arr = np.ascontiguousarray(id_raw, dtype=np.float32)

    out_pos = np.empty_like(v_arr)
    st_c = _CPrismStats()
    with inner_bvh._lock:
        if inner_bvh._handle is None:
            raise RuntimeError("NativeBvh handle has been closed")
        if hasattr(lib, "angelo_def_layer_prism_project_v2"):
            rc = int(lib.angelo_def_layer_prism_project_v2(
                inner_bvh._handle, _f32_ptr(id_arr), _f32_ptr(v_arr), nv, _i32_ptr(t_arr), nt,
                _f32_ptr(d_arr), _f32_ptr(mw_arr), _i32_ptr(wr_arr),
                gap_f, search_f, slope_f, passes_i, smooth_i,
                _f32_ptr(out_pos), ctypes.byref(st_c),
            ))
        else:
            if id_arr is not None:
                raise RuntimeError("Native library predates angelo_def_layer_prism_project_v2 (inner_dirs unsupported)")
            rc = int(lib.angelo_def_layer_prism_project(
                inner_bvh._handle, _f32_ptr(v_arr), nv, _i32_ptr(t_arr), nt,
                _f32_ptr(d_arr), _f32_ptr(mw_arr), _i32_ptr(wr_arr),
                gap_f, search_f, slope_f, passes_i, smooth_i,
                _f32_ptr(out_pos), ctypes.byref(st_c),
            ))
    if rc != 0:
        if rc in (-2, -3):
            raise ValueError(f"Native prism layer projection rejected invalid inputs (rc={rc})")
        raise RuntimeError(f"Native prism layer projection failed (rc={rc})")
    return out_pos.astype(np.float64), prism_stats_to_dict(st_c)


def scan_unsigned_clearance_native(inner_bvh, outer_verts, outer_tris, *, gap_m=0.002):
    """Read-only order-independent unsigned tri-vs-tri clearance & crossing scan (for equal-order siblings)."""
    import numpy as np
    from .deformable_bvh_bridge import NativeBvh

    if inner_bvh is None:
        return None
    if not isinstance(inner_bvh, NativeBvh):
        raise TypeError(f"inner_bvh must be a NativeBvh instance, got {type(inner_bvh).__name__}")
    lib = _load_prism_lib()
    if lib is None or not hasattr(lib, "angelo_def_layer_unsigned_clearance_scan"):
        return None
    gap_f = _check_float_param(gap_m, 0.0, 0.25, "gap_m")
    v_raw = np.asarray(outer_verts, dtype=np.float64)
    if v_raw.ndim != 2 or v_raw.shape[1] != 3 or not np.all(np.isfinite(v_raw)):
        raise ValueError(f"outer_verts must be finite (N, 3), got {v_raw.shape}")
    nv = int(v_raw.shape[0])
    t_raw = np.asarray(outer_tris)
    if t_raw.ndim != 2 or t_raw.shape[1] != 3:
        raise ValueError(f"outer_tris must have shape (T, 3), got {t_raw.shape}")
    nt = int(t_raw.shape[0])
    if nv == 0 or nt == 0:
        return prism_stats_to_dict(_CPrismStats())
    t_arr = _validate_int_indices(t_raw, (nt, 3), nv, "outer_tris")
    v_arr = np.ascontiguousarray(v_raw, dtype=np.float32)
    st_c = _CPrismStats()
    with inner_bvh._lock:
        if inner_bvh._handle is None:
            raise RuntimeError("NativeBvh handle has been closed")
        rc = int(lib.angelo_def_layer_unsigned_clearance_scan(
            inner_bvh._handle, _f32_ptr(v_arr), nv, _i32_ptr(t_arr), nt, gap_f, ctypes.byref(st_c),
        ))
    if rc != 0:
        raise RuntimeError(f"Native unsigned clearance scan failed (rc={rc})")
    return prism_stats_to_dict(st_c)


def verify_multilayer_clearance_native(
    layer_verts, layer_tris, layer_orders, thicknesses, clearances,
    body_bvh, *, layer_gap_m=0.0018, scope="DELIVERED",
):
    """Read-only triangle-level geometric + directional clearance verification on delivered meshes."""
    n_layers = len(layer_verts)
    unavail = {
        "status": "UNAVAILABLE", "scope": scope, "clearance_verified": False, "ran": False,
        "remaining_intersections": 0, "max_residual_m": 0.0, "failed_layers": n_layers,
    }
    if n_layers == 0:
        return {"status": "CLEAN", "scope": scope, "clearance_verified": True, "ran": True,
                "remaining_intersections": 0, "max_residual_m": 0.0, "failed_layers": 0}
    from .deformable_bvh_bridge import NativeBvh
    if body_bvh is None or not isinstance(body_bvh, NativeBvh) or not prism_project_available():
        return unavail
    import numpy as np

    lbvhs, ldirs = [None] * n_layers, [None] * n_layers
    failed_flags = [False] * n_layers
    rem_total, max_res = 0, 0.0
    try:
        for i in range(n_layers):
            v = np.asarray(layer_verts[i], dtype=np.float64)
            t = np.asarray(layer_tris[i], dtype=np.int32)
            if len(v) == 0:
                continue
            if len(t) == 0:
                failed_flags[i] = True
                continue
            try:
                _np, nrm, _sd = body_bvh.query(v)
                nlen = np.linalg.norm(nrm, axis=1, keepdims=True)
                ldirs[i] = np.where(nlen > 1e-6, nrm / np.maximum(nlen, 1e-6), np.array([0.0, 0.0, 1.0]))
                lbvhs[i] = NativeBvh(v, t, geom_only=True)
            except (RuntimeError, ValueError, OSError):
                failed_flags[i] = True
        for s in range(n_layers):
            v = np.asarray(layer_verts[s], dtype=np.float64)
            t = np.asarray(layer_tris[s], dtype=np.int32)
            if len(v) == 0:
                continue
            if len(t) == 0 or ldirs[s] is None:
                failed_flags[s] = True
                continue
            zeros_mob = np.zeros(len(v), dtype=np.float32)
            clr_s = max(0.0, float(clearances[s]))
            try:
                _op, st_b = project_layer_prism_native(
                    body_bvh, v, t, ldirs[s], movable_weights=zeros_mob,
                    gap_m=clr_s, search_m=max(clr_s * 2.5, 0.010), max_passes=1, smooth_iters=0,
                )
                rem_total += int(st_b["remaining_intersections"])
                max_res = max(max_res, float(st_b["max_residual_m"]))
            except (RuntimeError, ValueError, OSError):
                failed_flags[s] = True
            for p in range(n_layers):
                if p == s or int(layer_orders[p]) > int(layer_orders[s]):
                    continue
                is_sib = (int(layer_orders[p]) == int(layer_orders[s]))
                if is_sib and p > s:
                    continue
                if len(layer_verts[p]) == 0:
                    continue
                if lbvhs[p] is None or ldirs[p] is None:
                    failed_flags[s] = True
                    continue
                sep = max(0.0, 0.5 * (float(thicknesses[p]) + float(thicknesses[s])) + float(layer_gap_m))
                try:
                    if is_sib:
                        st_u = scan_unsigned_clearance_native(lbvhs[p], v, t, gap_m=sep)
                        if st_u is None:
                            failed_flags[s] = True
                        else:
                            rem_total += int(st_u["remaining_intersections"])
                            max_res = max(max_res, float(st_u["max_residual_m"]))
                    else:
                        _op, st_p = project_layer_prism_native(
                            lbvhs[p], v, t, ldirs[s], inner_dirs=ldirs[p], movable_weights=zeros_mob,
                            gap_m=sep, search_m=max(sep * 3.0, 0.015), max_passes=1, smooth_iters=0,
                        )
                        rem_total += int(st_p["remaining_intersections"])
                        max_res = max(max_res, float(st_p["max_residual_m"]))
                except (RuntimeError, ValueError, OSError):
                    failed_flags[s] = True
    finally:
        for b in lbvhs:
            if b is not None:
                b.close()
    n_fail = sum(1 for f in failed_flags if f)
    status = "FAILED" if n_fail > 0 else ("RESIDUAL" if rem_total > 0 else "CLEAN")
    return {
        "status": status, "scope": scope, "clearance_verified": (n_fail == 0), "ran": True,
        "remaining_intersections": int(rem_total), "max_residual_m": round(float(max_res), 6),
        "failed_layers": int(n_fail),
    }


def update_delivered_multilayer_receipt(rec, out_list, layers, body_query, thicknesses, clearances, *, layer_gap_m=0.0018, keep_vel=False):
    """Re-measure body, inter-layer, and triangle-level prism clearance on delivered high-res meshes."""
    import numpy as np
    from .cloth_contact_hash import MeshSurfaceIndex
    from .cloth_fit_metrics import measure_inter_layer_penetration_bsd

    rec_layers = rec.get("layers") or []
    # Match exact solver layer ordering (including equal-order median-distance ordering) via (name, layer_order).
    key_to_idx = {}
    for i, lyr in enumerate(layers):
        key_to_idx.setdefault((lyr.name, int(lyr.layer_order)), []).append(i)
    order, used = [], set()
    for lr in rec_layers:
        cand = key_to_idx.get((lr.get("name"), int(lr.get("layer_order", 1))))
        if cand:
            oi = cand.pop(0)
            order.append(oi)
            used.add(oi)
    for i in sorted(range(len(layers)), key=lambda idx: (int(layers[idx].layer_order), idx)):
        if i not in used:
            order.append(i)
    total_b, max_bp, total_l, max_lp = 0, 0.0, 0, 0.0
    idxs = {}
    try:
        for pos_s, orig_i in enumerate(order):
            x = out_list[orig_i]
            _nf, _nmf, sdf = body_query(x)
            bc = int(np.count_nonzero(sdf < -1e-4))
            bp = round(float(max(0.0, -float(np.min(sdf)))) * 1000.0, 3) if len(sdf) else 0.0
            total_b, max_bp = total_b + bc, max(max_bp, bp)
            lc, lp = 0, 0.0
            for prev_s in range(pos_s):
                pi = order[prev_s]
                if len(layers[pi].tris) == 0:
                    continue
                if pi not in idxs:
                    idxs[pi] = MeshSurfaceIndex(out_list[pi], layers[pi].tris)
                c_ij, mp_mm, _pd = measure_inter_layer_penetration_bsd(x, idxs[pi], body_query)
                lc, lp = lc + int(c_ij), max(lp, round(float(mp_mm), 3))
            total_l, max_lp = total_l + lc, max(max_lp, lp)
            if pos_s < len(rec_layers):
                lr = rec_layers[pos_s]
                lr["post_body_clipped_verts"], lr["post_body_penetration_mm"] = bc, bp
                lr["post_inter_layer_clipped_verts"], lr["post_inter_layer_penetration_mm"] = lc, lp
    finally:
        for idx_o in idxs.values():
            idx_o.close()
    rec["post_body_clipped_verts"], rec["post_body_penetration_mm"] = total_b, round(max_bp, 3)
    rec["post_inter_layer_clipped_verts"], rec["post_inter_layer_penetration_mm"] = total_l, round(max_lp, 3)
    if isinstance(rec.get("prism"), dict):
        rec["proxy_prism"] = {**rec["prism"], "scope": "PROXY_CAGE"}
    if not keep_vel:
        dv = verify_multilayer_clearance_native(
            out_list, [l.tris for l in layers], [int(l.layer_order) for l in layers],
            thicknesses, clearances, getattr(body_query, "native_bvh", None),
            layer_gap_m=layer_gap_m, scope="DELIVERED_HIGHRES",
        )
        rec["prism"], rec["clearance_verified"] = dv, bool(dv.get("clearance_verified", False))
