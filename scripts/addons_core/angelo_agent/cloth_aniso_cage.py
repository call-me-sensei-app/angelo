# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Calibrated anisotropic warp/weft/bias pattern drape and proxy-cage solver for >150k-vert garments.

Pure Python + lazy NumPy (bare-Python safe; no module-level ``bpy`` or ``numpy``).
"""

from dataclasses import dataclass
import math

PROXY_CAGE_AUTO_THRESHOLD = 40000
PROXY_CAGE_TARGET_VERTS = 10000

# Calibrated directional stiffness multipliers (warp_k, weft_k, bias_k) per fabric preset.
FABRIC_GRAIN_ANISOTROPY = {
    "COTTON_POPLIN": (1.12, 0.94, 0.36),
    "COTTON_JERSEY": (0.78, 0.42, 0.55),
    "DENIM_TWILL": (1.28, 0.92, 0.34),
    "WOOL_GABARDINE": (1.18, 0.95, 0.40),
    "SILK_CHARMEUSE": (1.06, 0.84, 0.22),
    "CHIFFON_SHEER": (0.96, 0.78, 0.18),
    "LEATHER_SOFT": (1.00, 0.96, 0.88),
    "JACKET_LEATHER": (1.04, 0.96, 0.92),
    "LEATHER_HEAVY": (1.04, 0.98, 0.96),
    "FAUX_LEATHER": (1.08, 0.96, 0.74),
    "HEAVY_DENIM": (1.28, 0.92, 0.34),
    "SATIN_WEAVE": (1.06, 0.84, 0.22),
    "SILK_SATIN_88": (1.06, 0.84, 0.22),
    "SILK_CHIFFON": (0.96, 0.78, 0.18),
    "PLEATED_POLY_TWILL": (1.30, 1.04, 0.48),
    "NEOPRENE_SCUBA": (0.90, 0.86, 0.78),
    "STIFF_PLEAT": (1.30, 1.04, 0.48),
    "LINEN_WOVEN": (1.22, 0.96, 0.32),
}


def get_fabric_grain_ratios(fabric_preset):
    """Return calibrated ``(warp_k, weft_k, bias_k)`` directional multipliers for ``fabric_preset``."""
    key = str(fabric_preset or "COTTON_POPLIN").strip().upper()
    return FABRIC_GRAIN_ANISOTROPY.get(key, (1.10, 0.92, 0.38))


def _edge_grain_weights(verts, edges, uv_coords=None):
    """Compute per-edge ``(s2_warp, c2_weft, b_bias)`` grain decomposition in ``[0, 1]``."""
    import numpy as np

    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    ne = len(e)
    if ne == 0:
        z = np.zeros(0, dtype=np.float64)
        return z, z, z

    use_uv = False
    if uv_coords is not None:
        uv = np.asarray(uv_coords, dtype=np.float64)
        if uv.ndim == 2 and uv.shape[0] >= len(verts) and uv.shape[1] >= 2 and np.all(np.isfinite(uv)):
            duv = uv[e[:, 1], :2] - uv[e[:, 0], :2]
            uv_n2 = duv[:, 0] ** 2 + duv[:, 1] ** 2
            if float(np.mean(uv_n2 > 1e-12)) > 0.5:
                use_uv = True
                inv_n2 = 1.0 / np.maximum(uv_n2, 1e-12)
                c2 = np.where(uv_n2 > 1e-12, (duv[:, 0] ** 2) * inv_n2, 0.5)
                s2 = np.where(uv_n2 > 1e-12, (duv[:, 1] ** 2) * inv_n2, 0.5)

    if not use_uv:
        v = np.asarray(verts, dtype=np.float64)
        dv3 = v[e[:, 1]] - v[e[:, 0]]
        horiz2 = dv3[:, 0] ** 2 + dv3[:, 1] ** 2
        vert2 = dv3[:, 2] ** 2
        tot2 = horiz2 + vert2
        inv_t2 = 1.0 / np.maximum(tot2, 1e-12)
        c2 = np.where(tot2 > 1e-12, horiz2 * inv_t2, 0.5)
        s2 = np.where(tot2 > 1e-12, vert2 * inv_t2, 0.5)

    b_bias = np.clip(4.0 * s2 * c2, 0.0, 1.0)
    return s2, c2, b_bias


def compute_anisotropic_edge_alphas(
    verts,
    edges,
    base_alpha,
    *,
    fabric_preset="COTTON_POPLIN",
    uv_coords=None,
    anisotropy_strength=1.0,
):
    """Return per-edge XPBD compliances ``(E,)`` modulated by calibrated warp/weft/bias grain.

    Hits ``warp_k`` exactly along warp (V / vertical), ``weft_k`` along weft (U / circumferential),
    and ``bias_k`` along 45-degree bias. Guaranteed strictly positive and finite.
    """
    import numpy as np

    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    ne = len(e)
    if ne == 0:
        return np.zeros(0, dtype=np.float64)

    warp_k, weft_k, bias_k = get_fabric_grain_ratios(fabric_preset)
    s2, c2, b_bias = _edge_grain_weights(verts, e, uv_coords=uv_coords)
    k_dir = (1.0 - b_bias) * (warp_k * s2 + weft_k * c2) + b_bias * bias_k
    blend = max(0.0, min(1.0, float(anisotropy_strength)))
    eff_k = np.maximum(0.12, (1.0 - blend) + blend * k_dir)
    base = max(0.0, float(base_alpha))
    if base <= 1e-12:
        # Even at zero base compliance, allow soft bias/weft shear relative to rigid warp.
        base = 1e-5
    return (base / eff_k).astype(np.float64)


def measure_anisotropic_grain_strain(verts, edges, rest_lens, *, uv_coords=None):
    """Report directional ``(warp_strain_mean, weft_strain_mean, bias_shear_mean)``."""
    import numpy as np

    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    if len(e) == 0 or len(rest_lens) == 0:
        return {"warp_strain_mean": 0.0, "weft_strain_mean": 0.0, "bias_shear_mean": 0.0}
    rl = np.asarray(rest_lens, dtype=np.float64)
    cur = np.linalg.norm(verts[e[:, 1]] - verts[e[:, 0]], axis=1)
    valid = rl > 1e-8
    if not np.any(valid):
        return {"warp_strain_mean": 0.0, "weft_strain_mean": 0.0, "bias_shear_mean": 0.0}
    strain = np.abs(cur[valid] - rl[valid]) / rl[valid]
    s2, c2, b_bias = _edge_grain_weights(verts, e[valid], uv_coords=uv_coords)
    w_warp = (1.0 - b_bias) * s2
    w_weft = (1.0 - b_bias) * c2
    w_bias = b_bias

    def _wmean(w):
        ws = float(np.sum(w))
        return round(float(np.sum(strain * w) / ws), 5) if ws > 1e-8 else 0.0

    return {
        "warp_strain_mean": _wmean(w_warp),
        "weft_strain_mean": _wmean(w_weft),
        "bias_shear_mean": _wmean(w_bias),
    }


def extract_vertex_uvs_from_mesh(mesh_data):
    """Extract per-vertex averaged ``(N, 2)`` UVs from ``UV_Metric`` or active UV layer (or ``None``)."""
    import numpy as np

    uv_layers = getattr(mesh_data, "uv_layers", None)
    if not uv_layers or len(uv_layers) == 0:
        return None
    uv_layer = uv_layers.get("UV_Metric") or uv_layers.active or uv_layers[0]
    n_verts = len(mesh_data.vertices)
    n_loops = len(mesh_data.loops)
    if n_verts == 0 or n_loops == 0 or len(uv_layer.data) != n_loops:
        return None
    loop_vi = np.empty(n_loops, dtype=np.int32)
    mesh_data.loops.foreach_get("vertex_index", loop_vi)
    loop_uv = np.empty(n_loops * 2, dtype=np.float32)
    uv_layer.data.foreach_get("uv", loop_uv)
    loop_uv = loop_uv.reshape(n_loops, 2).astype(np.float64)
    uv_acc = np.zeros((n_verts, 2), dtype=np.float64)
    uv_cnt = np.zeros(n_verts, dtype=np.float64)
    np.add.at(uv_acc, loop_vi, loop_uv)
    np.add.at(uv_cnt, loop_vi, 1.0)
    ok = uv_cnt > 0.0
    uv_acc[ok] /= uv_cnt[ok, None]
    return uv_acc


def _tri_local_frames(verts, tris):
    """Build deterministic orthonormal local frames ``(origin, t1, t2, nrm)`` for triangles."""
    import numpy as np

    p0 = verts[tris[:, 0]]
    p1 = verts[tris[:, 1]]
    p2 = verts[tris[:, 2]]
    e1 = p1 - p0
    e2 = p2 - p0
    l1 = np.linalg.norm(e1, axis=1, keepdims=True)
    t1 = np.where(l1 > 1e-9, e1 / np.maximum(l1, 1e-9), np.array([1.0, 0.0, 0.0]))
    n_raw = np.cross(e1, e2)
    ln = np.linalg.norm(n_raw, axis=1, keepdims=True)
    nrm = np.where(ln > 1e-12, n_raw / np.maximum(ln, 1e-12), np.array([0.0, 0.0, 1.0]))
    t2 = np.cross(nrm, t1)
    l2 = np.linalg.norm(t2, axis=1, keepdims=True)
    t2 = np.where(l2 > 1e-9, t2 / np.maximum(l2, 1e-9), np.array([0.0, 1.0, 0.0]))
    return p0, t1, t2, nrm


@dataclass
class ProxyCageBinding:
    """Deterministic voxel-clustered proxy cage + local-frame binding for high-res (>150k) cloth."""

    proxy_verts: object
    proxy_edges: object
    proxy_tris: object
    proxy_cloth_mask: object
    proxy_pin_weights: object
    vert_to_proxy: object
    bind_tri: object
    bind_bary: object
    bind_local_off: object
    orig_vert_count: int
    proxy_vert_count: int


def build_proxy_cage(
    verts,
    edges,
    tris,
    *,
    cloth_mask=None,
    pin_weights=None,
    target_verts=PROXY_CAGE_TARGET_VERTS,
):
    """Build an adaptive voxel-clustered proxy cage with exact triangle local-frame binding."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    n = len(v)
    cm = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    pw = np.zeros(n, dtype=np.float64) if pin_weights is None else np.asarray(pin_weights, dtype=np.float64)
    t_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
    e_arr = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if len(edges) else np.zeros((0, 2), dtype=np.int32)

    vmin, vmax = v.min(axis=0), v.max(axis=0)
    span = np.maximum(vmax - vmin, 1e-4)
    # Estimate surface voxel pitch for ~target_verts occupied surface cells (O(N) via 1D lexsort).
    surf_area_est = max(2.0 * (span[0] * span[1] + span[1] * span[2] + span[0] * span[2]), 1e-4)
    cell = math.sqrt(surf_area_est / max(float(target_verts) * 1.15, 64.0))
    cell = max(cell, float(np.max(span)) / 320.0)

    # Refine cell size once if too coarse or too fine.
    for _ in range(3):
        ijk = np.floor((v - vmin) / max(cell, 1e-6)).astype(np.int64)
        # Keep cloth and rigid vertices in distinct cells so rigid clusters never merge into cloth.
        cell_keys = (ijk[:, 0] << 42) ^ (ijk[:, 1] << 21) ^ ijk[:, 2] ^ (cm.astype(np.int64) << 62)
        uniq, inv = np.unique(cell_keys, return_inverse=True)
        n_p = len(uniq)
        if n_p > target_verts * 1.65:
            cell *= math.sqrt(n_p / float(target_verts))
        elif n_p < min(n // 2, target_verts * 0.45) and cell > 1e-4:
            cell *= max(0.5, math.sqrt(max(n_p, 1) / float(target_verts)))
        else:
            break

    inv = inv.astype(np.int32)
    n_p = len(uniq)
    p_verts = np.zeros((n_p, 3), dtype=np.float64)
    p_cnt = np.zeros(n_p, dtype=np.float64)
    np.add.at(p_verts, inv, v)
    np.add.at(p_cnt, inv, 1.0)
    p_verts /= np.maximum(p_cnt[:, None], 1.0)

    p_cloth_sum = np.zeros(n_p, dtype=np.float64)
    np.add.at(p_cloth_sum, inv, cm.astype(np.float64))
    p_cm = p_cloth_sum >= (0.5 * p_cnt)

    p_pw = np.zeros(n_p, dtype=np.float64)
    np.maximum.at(p_pw, inv, pw)

    # Remap & deduplicate non-degenerate proxy triangles.
    if len(t_arr):
        pt_raw = inv[t_arr]
        non_deg = (pt_raw[:, 0] != pt_raw[:, 1]) & (pt_raw[:, 1] != pt_raw[:, 2]) & (pt_raw[:, 0] != pt_raw[:, 2])
        pt_raw = pt_raw[non_deg]
        if len(pt_raw):
            pt_sorted = np.sort(pt_raw, axis=1)
            _, keep_ti = np.unique(pt_sorted, axis=0, return_index=True)
            p_tris = pt_raw[np.sort(keep_ti)].astype(np.int32)
        else:
            p_tris = np.zeros((0, 3), dtype=np.int32)
    else:
        p_tris = np.zeros((0, 3), dtype=np.int32)

    # Remap & deduplicate proxy edges (combining remapped original edges + proxy triangle edges).
    e_pieces = []
    if len(e_arr):
        pe_raw = inv[e_arr]
        pe_raw = pe_raw[pe_raw[:, 0] != pe_raw[:, 1]]
        if len(pe_raw):
            e_pieces.append(pe_raw)
    if len(p_tris):
        e_pieces.append(p_tris[:, [0, 1]])
        e_pieces.append(p_tris[:, [1, 2]])
        e_pieces.append(p_tris[:, [2, 0]])
    if e_pieces:
        pe_all = np.vstack(e_pieces)
        pe_ord = np.column_stack([np.minimum(pe_all[:, 0], pe_all[:, 1]), np.maximum(pe_all[:, 0], pe_all[:, 1])])
        p_edges = np.unique(pe_ord, axis=0).astype(np.int32)
    else:
        p_edges = np.zeros((0, 2), dtype=np.int32)

    # Bind each high-res vertex to its nearest proxy triangle in local orthonormal frame.
    bind_tri = np.full(n, -1, dtype=np.int32)
    bind_bary = np.zeros((n, 3), dtype=np.float64)
    bind_off = np.zeros((n, 3), dtype=np.float64)

    if len(p_tris) > 0:
        from .deformable_bvh_bridge import try_create_native_bvh

        nbvh = try_create_native_bvh(p_verts, p_tris)
        if nbvh is not None:
            try:
                near_p, _nrm, _sd, tri_idx, bary = nbvh.query(v, max_radius=0.0, return_tri=True, return_bary=True)
            finally:
                nbvh.close()
            ok = tri_idx >= 0
            bind_tri[ok] = tri_idx[ok]
            bind_bary[ok] = bary[ok]
            _p0, t1, t2, nrm = _tri_local_frames(p_verts, p_tris)
            ti_ok = bind_tri[ok]
            diff = v[ok] - near_p[ok]
            bind_off[ok, 0] = np.einsum("ij,ij->i", diff, t1[ti_ok])
            bind_off[ok, 1] = np.einsum("ij,ij->i", diff, t2[ti_ok])
            bind_off[ok, 2] = np.einsum("ij,ij->i", diff, nrm[ti_ok])
        else:
            # Pure-NumPy fallback: map each vertex via its proxy vertex's first incident triangle.
            v_tri = np.full(n_p, -1, dtype=np.int32)
            v_tri[p_tris[:, 0]] = np.arange(len(p_tris), dtype=np.int32)
            v_tri[p_tris[:, 1]] = np.arange(len(p_tris), dtype=np.int32)
            v_tri[p_tris[:, 2]] = np.arange(len(p_tris), dtype=np.int32)
            ti = v_tri[inv]
            ok = ti >= 0
            bind_tri[ok] = ti[ok]
            # Project onto triangle plane via barycentric/local frame anchored at vertex's proxy vertex.
            bind_bary[ok, 0] = 1.0
            _p0, t1, t2, nrm = _tri_local_frames(p_verts, p_tris)
            ti_ok = bind_tri[ok]
            diff = v[ok] - p_verts[p_tris[ti_ok, 0]]
            bind_off[ok, 0] = np.einsum("ij,ij->i", diff, t1[ti_ok])
            bind_off[ok, 1] = np.einsum("ij,ij->i", diff, t2[ti_ok])
            bind_off[ok, 2] = np.einsum("ij,ij->i", diff, nrm[ti_ok])

    return ProxyCageBinding(
        proxy_verts=p_verts,
        proxy_edges=p_edges,
        proxy_tris=p_tris,
        proxy_cloth_mask=p_cm,
        proxy_pin_weights=p_pw,
        vert_to_proxy=inv,
        bind_tri=bind_tri,
        bind_bary=bind_bary,
        bind_local_off=bind_off,
        orig_vert_count=n,
        proxy_vert_count=n_p,
    )


def reconstruct_from_proxy_cage(cage, solved_proxy_verts, orig_verts=None):
    """Reconstruct all high-res vertices from ``solved_proxy_verts`` via local-frame transfer."""
    import numpy as np

    pv_new = np.asarray(solved_proxy_verts, dtype=np.float64)
    n = cage.orig_vert_count
    out = np.empty((n, 3), dtype=np.float64)
    ok = cage.bind_tri >= 0
    if np.any(ok) and len(cage.proxy_tris) > 0:
        _p0, t1, t2, nrm = _tri_local_frames(pv_new, cage.proxy_tris)
        ti = cage.bind_tri[ok]
        tri_v = cage.proxy_tris[ti]
        base = (
            pv_new[tri_v[:, 0]] * cage.bind_bary[ok, 0:1]
            + pv_new[tri_v[:, 1]] * cage.bind_bary[ok, 1:2]
            + pv_new[tri_v[:, 2]] * cage.bind_bary[ok, 2:3]
        )
        off = cage.bind_local_off[ok]
        out[ok] = base + t1[ti] * off[:, 0:1] + t2[ti] * off[:, 1:2] + nrm[ti] * off[:, 2:3]
    if not np.all(ok):
        miss = ~ok
        disp = pv_new - cage.proxy_verts
        if orig_verts is not None:
            out[miss] = np.asarray(orig_verts, dtype=np.float64)[miss] + disp[cage.vert_to_proxy[miss]]
        else:
            out[miss] = pv_new[cage.vert_to_proxy[miss]]
    return out


def polish_highres_clearance(verts, cloth_mask, body_query, clearance_m):
    """Single batched C++ BVH clearance pass on full high-res mesh after proxy-cage transfer."""
    import numpy as np

    x = np.asarray(verts, dtype=np.float64).copy()
    ci = np.flatnonzero(cloth_mask)
    if len(ci) == 0:
        return x, 0
    near, nrm, sd = body_query(x[ci])
    hit = sd < float(clearance_m)
    if np.any(hit):
        x[ci[hit]] = near[hit] + nrm[hit] * float(clearance_m)
    return x, int(np.count_nonzero(hit))


def solve_single_via_proxy_cage(
    solve_fn, init_verts, edges, tris, body_query, *,
    cloth_mask=None, rigid_islands=(), rigid_bindings=(), pin_weights=None,
    clearance_mm=3.5, pattern_verts=None, target_verts=PROXY_CAGE_TARGET_VERTS, **kwargs,
):
    """Run ``solve_fn`` on an adaptive proxy cage, transfer back via local frames, and polish clearance."""
    import numpy as np
    from .cloth_refit_align import apply_rigid_islands

    x0 = np.asarray(init_verts, dtype=np.float64)
    n = len(x0)
    cm = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    cage = build_proxy_cage(x0, edges, tris, cloth_mask=cm, pin_weights=pin_weights, target_verts=target_verts)
    p_pat = None
    if pattern_verts is not None and len(pattern_verts) == n:
        pv = np.asarray(pattern_verts, dtype=np.float64)
        p_pat = np.zeros_like(cage.proxy_verts)
        cnt = np.zeros(cage.proxy_vert_count, dtype=np.float64)
        np.add.at(p_pat, cage.vert_to_proxy, pv)
        np.add.at(cnt, cage.vert_to_proxy, 1.0)
        p_pat /= np.maximum(cnt[:, None], 1.0)

    p_solved, rec = solve_fn(
        cage.proxy_verts, cage.proxy_edges, cage.proxy_tris, body_query,
        cloth_mask=cage.proxy_cloth_mask, rigid_islands=(), rigid_bindings=(),
        pin_weights=cage.proxy_pin_weights, clearance_mm=clearance_mm,
        pattern_verts=p_pat, proxy_cage_threshold=0, **kwargs,
    )
    out = reconstruct_from_proxy_cage(cage, p_solved, orig_verts=x0)
    clr_m = max(0.0005, float(clearance_mm) * 0.001)
    out, _ = polish_highres_clearance(out, cm, body_query, clr_m)
    if rigid_bindings:
        apply_rigid_islands(out, rigid_bindings)
    _nf, _nmf, sdf = body_query(out)
    rec["post_clipped_verts"] = int(np.count_nonzero(sdf < -1e-4))
    rec["post_max_penetration_mm"] = round(float(max(0.0, -float(np.min(sdf)))) * 1000.0, 3) if len(sdf) else 0.0
    rec["proxy_cage_used"] = True
    rec["proxy_cage_verts"] = int(cage.proxy_vert_count)
    return out, rec


def solve_multilayer_via_proxy_cage(
    solve_ml_fn, layers, body_query, *,
    proxy_cage_threshold=PROXY_CAGE_AUTO_THRESHOLD,
    target_verts=PROXY_CAGE_TARGET_VERTS, **kwargs,
):
    """Proxy-cage wrapper for multi-layer stacks containing ultra-dense (>40k..1M-vert) layers."""
    import numpy as np
    from dataclasses import replace
    from .cloth_fabric_library import resolve_fabric_physics
    from .cloth_refit_align import apply_rigid_islands

    cages = []
    proxy_layers = []
    for lyr in layers:
        nv = len(lyr.verts)
        if proxy_cage_threshold > 0 and nv > proxy_cage_threshold:
            x0 = np.asarray(lyr.verts, dtype=np.float64)
            cm = np.ones(nv, dtype=bool) if lyr.cloth_mask is None else np.asarray(lyr.cloth_mask, dtype=bool)
            cage = build_proxy_cage(x0, lyr.edges, lyr.tris, cloth_mask=cm, pin_weights=lyr.pin_weights, target_verts=target_verts)
            cages.append((cage, x0, cm, lyr))
            p_vel = None
            if getattr(lyr, "init_vel", None) is not None:
                iv = np.asarray(lyr.init_vel, dtype=np.float64).reshape(nv, 3)
                p_vel = np.zeros((cage.proxy_vert_count, 3), dtype=np.float64)
                cnt = np.bincount(cage.vert_to_proxy, minlength=cage.proxy_vert_count).astype(np.float64)
                for ax in range(3):
                    p_vel[:, ax] = np.bincount(cage.vert_to_proxy, weights=iv[:, ax], minlength=cage.proxy_vert_count) / np.maximum(cnt, 1.0)
            proxy_layers.append(replace(
                lyr, verts=cage.proxy_verts, edges=cage.proxy_edges, tris=cage.proxy_tris,
                cloth_mask=cage.proxy_cloth_mask, pin_weights=cage.proxy_pin_weights,
                rigid_islands=(), rigid_bindings=(), seam_pairs=None, pattern_verts=None, uv_coords=None,
                init_vel=p_vel,
            ))
        else:
            cages.append((None, None, None, lyr))
            proxy_layers.append(lyr)

    solved_proxy, rec = solve_ml_fn(proxy_layers, body_query, proxy_cage_threshold=0, **kwargs)
    out_list, p_vels, keep_vel = [], rec.get("layer_velocities"), bool(kwargs.get("return_velocities", False))
    out_vels = ([] if p_vels is not None else None)
    clearances, thicknesses = [], []
    for idx, ((cage, x0, cm, lyr), sp) in enumerate(zip(cages, solved_proxy)):
        phys = resolve_fabric_physics(lyr.fabric_preset, overrides=lyr.fabric_overrides)
        clr_m = max(0.0005, float(lyr.clearance_mm if lyr.clearance_mm is not None else phys["clearance_mm"]) * 0.001)
        clearances.append(clr_m); thicknesses.append(float(phys["thickness_m"]))
        if cage is not None:
            hi_base = reconstruct_from_proxy_cage(cage, sp, orig_verts=x0)
            hi = hi_base
            if not keep_vel:
                hi, _ = polish_highres_clearance(hi, cm, body_query, clr_m)
                if lyr.rigid_bindings: apply_rigid_islands(hi, lyr.rigid_bindings)
            out_list.append(hi)
            if out_vels is not None:
                pv = np.asarray(p_vels[idx], dtype=np.float64)
                out_vels.append((reconstruct_from_proxy_cage(cage, sp + pv * 1e-4, orig_verts=x0) - hi_base) / 1e-4)
        else:
            out_list.append(sp)
            if out_vels is not None: out_vels.append(p_vels[idx])
    rec["proxy_cage_used"] = True
    rec["proxy_cage_verts"] = [int(c[0].proxy_vert_count) if c[0] is not None else int(len(c[3].verts)) for c in cages]
    from .deformable_prism_bridge import update_delivered_multilayer_receipt
    update_delivered_multilayer_receipt(
        rec, out_list, layers, body_query, thicknesses, clearances,
        layer_gap_m=float(kwargs.get("layer_gap_mm", 1.8)) * 0.001, keep_vel=keep_vel,
    )
    if out_vels is not None: rec["layer_velocities"] = out_vels
    return out_list, rec
