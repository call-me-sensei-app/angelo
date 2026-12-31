# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native C++17 Eigen ctypes bridge for Robust Weight Inpainting (with NumPy PCG fallback).

Dispatches ``build_cotangent_graph`` and ``solve_harmonic_inpaint`` to ``bf_intern_angelo_gpu_sim``
(``angelo_weight_cotangent_graph_v1`` / ``angelo_weight_inpaint_v1``) across macOS, Windows, and
Linux, and falls back seamlessly to ``weight_inpaint_numpy`` for host-only tests.
"""

import ctypes
import threading

import numpy as np

from . import gpu_sim_native_bridge as _base
from .weight_inpaint_numpy import (  # noqa: F401
    CONSTRAINT_HARD,
    CONSTRAINT_SOFT,
    CONSTRAINT_UNKNOWN,
    build_cotangent_graph_numpy,
    dense_anchors_to_csr,
    solve_harmonic_numpy,
)

ABI_V1 = 1
FLAG_NONE = 0
FLAG_ALLOW_PCG_FALLBACK = 1 << 0
FLAG_FORCE_PCG = 1 << 1

STATUS_OK = 0
STATUS_NAMES = {
    0: "OK",
    1: "INVALID_ARGUMENT",
    2: "INVALID_GRAPH",
    3: "UNANCHORED_COMPONENT",
    4: "FACTORIZATION_FAILED",
    5: "SOLVE_FAILED",
    6: "NONFINITE_RESULT",
    7: "NUMERICAL_VALIDATION_FAILED",
    8: "MEMORY_BUDGET_EXCEEDED",
}

_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_u8_p = ctypes.POINTER(ctypes.c_uint8)
_c_f64_p = ctypes.POINTER(ctypes.c_double)


class _WeightInpaintInputC(ctypes.Structure):
    _fields_ = [
        ("struct_bytes", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("vertex_count", ctypes.c_int32),
        ("edge_count", ctypes.c_int32),
        ("bone_count", ctypes.c_int32),
        ("sample_nnz", ctypes.c_int32),
        ("rhs_block_columns", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("edge_vertices", _c_i32_p),
        ("edge_weights", _c_f64_p),
        ("constraint_kind", _c_u8_p),
        ("constraint_strength", _c_f64_p),
        ("sample_offsets", _c_i32_p),
        ("sample_bones", _c_i32_p),
        ("sample_weights", _c_f64_p),
        ("output_weights", _c_f64_p),
    ]


class _WeightInpaintStatsC(ctypes.Structure):
    _fields_ = [
        ("struct_bytes", ctypes.c_uint32),
        ("abi_version", ctypes.c_uint32),
        ("unknown_count", ctypes.c_int32),
        ("soft_anchor_count", ctypes.c_int32),
        ("component_count", ctypes.c_int32),
        ("unanchored_component_count", ctypes.c_int32),
        ("matrix_nnz", ctypes.c_uint64),
        ("factor_nnz", ctypes.c_uint64),
        ("maximum_residual", ctypes.c_double),
        ("minimum_weight", ctypes.c_double),
        ("maximum_partition_error", ctypes.c_double),
        ("factor_ms", ctypes.c_double),
        ("solve_ms", ctypes.c_double),
        ("used_pcg", ctypes.c_int32),
        ("reserved", ctypes.c_int32),
    ]


_PROBE_LOCK = threading.Lock()
_FNS_PROBED = False
_INPAINT_FN = None
_COT_FN = None


def _get_native_fns():
    global _FNS_PROBED, _INPAINT_FN, _COT_FN
    if _FNS_PROBED:
        return _INPAINT_FN, _COT_FN
    with _PROBE_LOCK:
        if _FNS_PROBED:
            return _INPAINT_FN, _COT_FN
        fn_in_local = None
        fn_cot_local = None
        if ctypes.sizeof(_WeightInpaintInputC) == 96 and ctypes.sizeof(_WeightInpaintStatsC) == 88:
            lib = _base._load_library()
            if lib is not None:
                fn_in = getattr(lib, "angelo_weight_inpaint_v1", None)
                if fn_in is not None:
                    fn_in.argtypes = [
                        ctypes.POINTER(_WeightInpaintInputC),
                        ctypes.POINTER(_WeightInpaintStatsC),
                        ctypes.c_char_p,
                        ctypes.c_uint32,
                    ]
                    fn_in.restype = ctypes.c_int32
                    fn_in_local = fn_in
                fn_cot = getattr(lib, "angelo_weight_cotangent_graph_v1", None)
                if fn_cot is not None:
                    fn_cot.argtypes = [
                        ctypes.c_int32,
                        _c_f64_p,
                        ctypes.c_int32,
                        _c_i32_p,
                        ctypes.c_int32,
                        _c_i32_p,
                        _c_i32_p,
                        _c_f64_p,
                        _c_f64_p,
                    ]
                    fn_cot.restype = ctypes.c_int32
                    fn_cot_local = fn_cot
        _INPAINT_FN = fn_in_local
        _COT_FN = fn_cot_local
        _FNS_PROBED = True
        return _INPAINT_FN, _COT_FN


def weight_inpaint_native_available():
    """Return True when the compiled C++17 Eigen ``angelo_weight_inpaint_v1`` symbol is loaded."""
    fn_in, _fn_cot = _get_native_fns()
    return fn_in is not None


def weight_inpaint_graph_native_available():
    """Return True when the compiled C++17 ``angelo_weight_cotangent_graph_v1`` symbol is loaded."""
    _fn_in, fn_cot = _get_native_fns()
    return fn_cot is not None


def build_cotangent_graph(verts_xyz, tris_ijk, *, use_native=True):
    """Build positive clamped cotangent graph via native C++17 (or pure-NumPy fallback)."""
    v = np.require(np.asarray(verts_xyz, dtype=np.float64).reshape(-1, 3), dtype=np.float64, requirements=["C", "A"])
    t_raw = np.asarray(tris_ijk).reshape(-1, 3) if len(tris_ijk) else np.zeros((0, 3), dtype=np.int32)
    if len(t_raw) and (int(np.min(t_raw)) < 0 or int(np.max(t_raw)) >= len(v)):
        raise ValueError("Triangle vertex indices out of bounds")
    t = np.require(t_raw, dtype=np.int32, requirements=["C", "A"])
    n = len(v)
    if n == 0 or len(t) == 0:
        return (
            np.zeros((0, 2), dtype=np.int32),
            np.zeros(0, dtype=np.float64),
            np.zeros(n, dtype=np.float64),
        )
    if use_native:
        _fn_in, fn_cot = _get_native_fns()
        if fn_cot is not None:
            ne_c = ctypes.c_int32(0)
            mass = np.zeros(n, dtype=np.float64)
            rc = fn_cot(
                n,
                v.ctypes.data_as(_c_f64_p),
                len(t),
                t.ctypes.data_as(_c_i32_p),
                0,
                ctypes.byref(ne_c),
                ctypes.cast(0, _c_i32_p),
                ctypes.cast(0, _c_f64_p),
                mass.ctypes.data_as(_c_f64_p),
            )
            if rc == STATUS_OK and ne_c.value >= 0:
                ne = int(ne_c.value)
                edges = np.empty((ne, 2), dtype=np.int32)
                weights = np.empty(ne, dtype=np.float64)
                if ne == 0:
                    return edges, weights, mass
                rc2 = fn_cot(
                    n,
                    v.ctypes.data_as(_c_f64_p),
                    len(t),
                    t.ctypes.data_as(_c_i32_p),
                    ne,
                    ctypes.byref(ne_c),
                    edges.ctypes.data_as(_c_i32_p),
                    weights.ctypes.data_as(_c_f64_p),
                    mass.ctypes.data_as(_c_f64_p),
                )
                if rc2 == STATUS_OK:
                    return edges, weights, mass
    return build_cotangent_graph_numpy(v, t)


def solve_harmonic_inpaint(
    n_verts,
    edge_vertices,
    edge_weights,
    constraint_kind,
    constraint_strength,
    sample_offsets,
    sample_bones,
    sample_weights,
    n_bones,
    *,
    backend="AUTO",
    rhs_block_columns=16,
    allow_pcg_fallback=True,
):
    """Solve positive-conductance harmonic weight inpainting via C++17 Eigen (or NumPy PCG fallback)."""
    n = int(n_verts)
    nb = int(n_bones)
    bk = str(backend or "AUTO").upper()
    if n == 0 or nb == 0:
        return np.zeros((n, nb), dtype=np.float64), {"backend": "NONE", "unknown_count": 0}
    if n < 0 or n > 1000000 or nb < 0 or nb > 4096:
        raise ValueError(f"Solver dimensions out of bounds (n_verts={n}, n_bones={nb})")

    edges_raw = np.asarray(edge_vertices).reshape(-1, 2) if len(edge_vertices) else np.zeros((0, 2), dtype=np.int32)
    ew = np.require(np.asarray(edge_weights, dtype=np.float64).reshape(-1), dtype=np.float64, requirements=["C", "A"])
    if len(ew) != len(edges_raw):
        raise ValueError(f"Edge and conductance counts differ ({len(edges_raw)} vs {len(ew)})")
    edges = np.require(edges_raw, dtype=np.int32, requirements=["C", "A"])
    ck_raw = np.asarray(constraint_kind).reshape(-1)
    if len(ck_raw) != n or (n > 0 and (int(np.min(ck_raw)) < 0 or int(np.max(ck_raw)) > 2)):
        raise ValueError("constraint_kind length mismatch or out-of-range enum value")
    ck = np.require(ck_raw, dtype=np.uint8, requirements=["C", "A"])
    cs = np.require(
        np.asarray(constraint_strength, dtype=np.float64).reshape(n) if constraint_strength is not None else np.zeros(n, dtype=np.float64),
        dtype=np.float64, requirements=["C", "A"],
    )
    so = np.require(np.asarray(sample_offsets, dtype=np.int32).reshape(n + 1), dtype=np.int32, requirements=["C", "A"])
    sb = np.require(np.asarray(sample_bones, dtype=np.int32).reshape(-1), dtype=np.int32, requirements=["C", "A"])
    sw = np.require(np.asarray(sample_weights, dtype=np.float64).reshape(-1), dtype=np.float64, requirements=["C", "A"])
    if len(sw) != len(sb):
        raise ValueError(f"CSR bone and weight counts differ ({len(sb)} vs {len(sw)})")

    if bk == "NUMPY":
        return solve_harmonic_numpy(n, edges, ew, ck, cs, so, sb, sw, nb)
    fn_in, _fn_cot = _get_native_fns()
    if fn_in is None:
        if bk == "NATIVE":
            raise RuntimeError("Native C++17 Eigen weight inpainting library is unavailable")
        return solve_harmonic_numpy(n, edges, ew, ck, cs, so, sb, sw, nb)
    out = np.require(np.zeros((n, nb), dtype=np.float64), dtype=np.float64, requirements=["C", "A"])

    flags = FLAG_ALLOW_PCG_FALLBACK if allow_pcg_fallback else FLAG_NONE
    if bk == "PCG":
        flags |= FLAG_FORCE_PCG

    inp = _WeightInpaintInputC()
    inp.struct_bytes = ctypes.sizeof(_WeightInpaintInputC)
    inp.abi_version = ABI_V1
    inp.vertex_count = n
    inp.edge_count = int(len(edges))
    inp.bone_count = nb
    inp.sample_nnz = int(len(sb))
    inp.rhs_block_columns = max(1, min(32, int(rhs_block_columns)))
    inp.flags = flags
    inp.edge_vertices = edges.ctypes.data_as(_c_i32_p) if len(edges) else ctypes.cast(0, _c_i32_p)
    inp.edge_weights = ew.ctypes.data_as(_c_f64_p) if len(ew) else ctypes.cast(0, _c_f64_p)
    inp.constraint_kind = ck.ctypes.data_as(_c_u8_p)
    inp.constraint_strength = cs.ctypes.data_as(_c_f64_p)
    inp.sample_offsets = so.ctypes.data_as(_c_i32_p)
    inp.sample_bones = sb.ctypes.data_as(_c_i32_p) if len(sb) else ctypes.cast(0, _c_i32_p)
    inp.sample_weights = sw.ctypes.data_as(_c_f64_p) if len(sw) else ctypes.cast(0, _c_f64_p)
    inp.output_weights = out.ctypes.data_as(_c_f64_p)

    st = _WeightInpaintStatsC()
    st.struct_bytes = ctypes.sizeof(_WeightInpaintStatsC)
    st.abi_version = ABI_V1
    err_buf = ctypes.create_string_buffer(256)

    rc = int(fn_in(ctypes.byref(inp), ctypes.byref(st), err_buf, 256))
    if rc != STATUS_OK:
        msg = err_buf.value.decode("utf-8", errors="replace").strip()
        name = STATUS_NAMES.get(rc, f"STATUS_{rc}")
        raise RuntimeError(f"angelo_weight_inpaint_v1 failed ({name}): {msg or 'solver error'}")

    return out, {
        "backend": "NATIVE_PCG" if st.used_pcg else "NATIVE_EIGEN_LDLT",
        "unknown_count": int(st.unknown_count),
        "soft_anchor_count": int(st.soft_anchor_count),
        "component_count": int(st.component_count),
        "unanchored_component_count": int(st.unanchored_component_count),
        "matrix_nnz": int(st.matrix_nnz),
        "factor_nnz": int(st.factor_nnz),
        "maximum_residual": float(st.maximum_residual),
        "minimum_weight": float(st.minimum_weight),
        "maximum_partition_error": float(st.maximum_partition_error),
        "factor_ms": round(float(st.factor_ms), 3),
        "solve_ms": round(float(st.solve_ms), 3),
        "used_pcg": int(st.used_pcg),
    }


def solve_weights_on_isolated_edges(raw_w, confident, iso_edges, verts, tris):
    """Exact Eigen harmonic weight inpainting over anchored components of a filtered edge subgraph."""
    from .weight_inpaint_shells import connected_components_from_edges

    arr = np.asarray(raw_w, dtype=np.float32 if np.asarray(raw_w).dtype == np.float32 else np.float64)
    n = len(arr)
    nb = arr.shape[1] if arr.ndim == 2 else 0
    conf = np.asarray(confident, dtype=bool).reshape(n)
    if n == 0 or nb == 0:
        return arr.copy(), conf.copy()
    rsum = np.sum(np.maximum(arr, 0.0), axis=1)
    eff_conf = conf & (rsum > 1e-9)
    if not np.any(~eff_conf) or not np.any(eff_conf) or iso_edges is None or len(iso_edges) == 0:
        return arr.copy(), eff_conf.copy()

    e = np.asarray(iso_edges, dtype=np.int32).reshape(-1, 2)
    u = np.minimum(e[:, 0], e[:, 1])
    v = np.maximum(e[:, 0], e[:, 1])
    keep = (u >= 0) & (v < n) & (u != v)
    if not np.any(keep):
        return arr.copy(), eff_conf.copy()
    keys = u[keep].astype(np.int64) * np.int64(n) + v[keep].astype(np.int64)
    ukeys = np.unique(keys)
    edges = np.column_stack([ukeys // n, ukeys % n]).astype(np.int32)

    comp_id, comps = connected_components_from_edges(n, edges)
    comp_has = np.zeros(len(comps), dtype=bool)
    np.logical_or.at(comp_has, comp_id[eff_conf], True)
    filled = comp_has[comp_id]
    if not np.any(filled & (~eff_conf)):
        return arr.copy(), filled

    ew = np.ones(len(edges), dtype=np.float64)
    if verts is not None and tris is not None and len(tris) > 0:
        c_edges, c_w, _mass = build_cotangent_graph(verts, tris)
        if len(c_edges) > 0:
            cu = np.minimum(c_edges[:, 0], c_edges[:, 1]).astype(np.int64)
            cv = np.maximum(c_edges[:, 0], c_edges[:, 1]).astype(np.int64)
            ckeys = cu * np.int64(n) + cv
            order = np.argsort(ckeys)
            ck_s = ckeys[order]
            cw_s = c_w[order]
            pos = np.searchsorted(ck_s, ukeys)
            hit = (pos < len(ck_s)) & (ck_s[np.minimum(pos, len(ck_s) - 1)] == ukeys)
            ew[hit] = np.maximum(cw_s[pos[hit]], 1e-6)

    sub_idx = np.flatnonzero(filled)
    sub_map = np.full(n, -1, dtype=np.int32)
    sub_map[sub_idx] = np.arange(len(sub_idx), dtype=np.int32)
    e_ok = (sub_map[edges[:, 0]] >= 0) & (sub_map[edges[:, 1]] >= 0)
    sub_edges = np.column_stack([sub_map[edges[e_ok, 0]], sub_map[edges[e_ok, 1]]]).astype(np.int32)
    sub_ew = ew[e_ok]
    sub_conf = eff_conf[sub_idx]

    sub_w = np.maximum(arr[sub_idx].astype(np.float64), 0.0)
    sub_w[~sub_conf] = 0.0
    active_cols = np.flatnonzero(np.any(sub_w[sub_conf] > 1e-12, axis=0))
    if len(active_cols) == 0:
        return arr.copy(), eff_conf.copy()
    sub_compact = sub_w[:, active_cols]
    csum = np.sum(sub_compact[sub_conf], axis=1, keepdims=True)
    sub_compact[sub_conf] /= np.maximum(csum, 1e-12)

    ck = np.where(sub_conf, CONSTRAINT_HARD, CONSTRAINT_UNKNOWN).astype(np.uint8)
    cs = np.zeros(len(sub_idx), dtype=np.float64)
    so, sb, sw = dense_anchors_to_csr(sub_compact, sub_conf)
    solved, _st = solve_harmonic_inpaint(
        len(sub_idx), sub_edges, sub_ew, ck, cs, so, sb, sw, len(active_cols),
    )
    out = arr.copy()
    out[sub_idx] = 0.0
    out[sub_idx[:, None], active_cols[None, :]] = solved.astype(out.dtype, copy=False)
    return out, filled
