# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 3-stage linear green-spill unmixing, UV lookahead & geodesic chromaticity inpainting.

Upgrades Angelo's Mesh-to-Hair chroma-key color recovery (zero bpy):
1. Stage 1 (Multi-Ring UV Lookahead & 7-Point Barycentric Quadrature): samples 7 barycentric points
   per triangle weighted by ``(1 - spill)^4``, scanning concentric UV rings around contaminated
   texels to recover clean interior hair pigments before unmixing.
2. Stage 2 (Calibrated Linear Alpha-Spill Unmixing): calibrates linear chroma-key vector ``K`` from
   high-confidence keyed skin triangles and local clean-hair prior ``H_0`` from low-spill hair
   triangles, solving ``alpha = clamp(((C - H_0) . (K - H_0)) / (||K - H_0||^2 + eps), 0, 1)`` and
   recovering ``H_hat = (C - alpha * K) / max(1 - alpha, eps)`` in linear RGB.
3. Stage 3 (5-Pass Welded-Graph Geodesic Chromaticity Inpainting): propagates clean chromaticity
   across welded mesh edges while preserving local root-occlusion luminance and respecting
   region/seam barriers (never bleeding across distinct hair_region_id or lip/mouth splits).
"""

import numpy as np

from .mesh_to_hair_split import rgb_to_hsv_array, srgb_to_linear, weld_coincident_vertices

# 7-point symmetric Dunavant/barycentric quadrature coordinates on a triangle.
_BARY_7 = np.array([
    [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0],
    [0.79742699, 0.10128651, 0.10128651],
    [0.10128651, 0.79742699, 0.10128651],
    [0.10128651, 0.10128651, 0.79742699],
    [0.05971587, 0.47014206, 0.47014206],
    [0.47014206, 0.05971587, 0.47014206],
    [0.47014206, 0.47014206, 0.05971587],
], dtype=np.float64)


def _chroma_spill_score(rgb, key_rgb):
    """Per-sample contamination score in ``[0, 1]`` for chroma key (including olive/chartreuse spill)."""
    c = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    k = np.clip(np.asarray(key_rgb, dtype=np.float64)[:3], 0.0, 1.0)
    k_hsv = rgb_to_hsv_array(k[None, :])[0]
    hsv = rgb_to_hsv_array(c)
    if k_hsv[1] < 0.18:
        d = np.linalg.norm(c - k[None, :], axis=-1)
        return np.clip(1.0 - d / 0.35, 0.0, 1.0)
    dom = int(np.argmax(k))
    others = [ch for ch in (0, 1, 2) if ch != dom]
    dh = np.abs(hsv[..., 0] - k_hsv[0])
    dh = np.minimum(dh, 1.0 - dh)
    # Include olive/chartreuse spill (broader hue band than strict key).
    h_score = np.clip(1.0 - dh / 0.22, 0.0, 1.0)
    s_score = np.clip((hsv[..., 1] - 0.14) / 0.50, 0.0, 1.0)
    dom_excess = c[..., dom] - np.maximum(c[..., others[0]], c[..., others[1]])
    e_score = np.clip((dom_excess + 0.04) / 0.22, 0.0, 1.0)
    return np.clip(h_score * (0.45 * s_score + 0.55 * e_score), 0.0, 1.0)


def sample_triangles_uv_lookahead(px_rgb, tri_uvs, *, key_rgb=(0.22, 0.92, 0.22),
                                  is_srgb=True, ring_radii_px=(4, 10, 18, 28)):
    """Stage 1: 7-point barycentric sampling + multi-ring UV lookahead for contaminated triangles.

    Args:
        px_rgb: ``(H, W, 3)`` image array in ``[0, 1]``.
        tri_uvs: ``(T, 3, 2)`` per-triangle corner UVs.
    Returns:
        ``(tri_linear_rgb (T, 3), spill_scores (T,))``.
    """
    img = np.clip(np.asarray(px_rgb, dtype=np.float64), 0.0, 1.0)
    h, w = img.shape[:2]
    uvs = np.asarray(tri_uvs, dtype=np.float64)
    nt = len(uvs)
    if nt == 0 or h == 0 or w == 0:
        return np.zeros((nt, 3), dtype=np.float64), np.zeros(nt, dtype=np.float64)

    # Evaluate 7 barycentric samples per triangle -> (T, 7, 2).
    q_uv = np.einsum("kb,tbd->tkd", _BARY_7, uvs)
    ix = np.clip(np.round((q_uv[..., 0] % 1.0) * (w - 1)).astype(np.int32), 0, w - 1)
    iy = np.clip(np.round((q_uv[..., 1] % 1.0) * (h - 1)).astype(np.int32), 0, h - 1)
    samp = img[iy, ix]  # (T, 7, 3)

    sp = _chroma_spill_score(samp, key_rgb)  # (T, 7)
    w_q = np.power(np.clip(1.0 - sp, 0.0, 1.0), 4.0) + 1e-4
    w_sum = np.sum(w_q, axis=1, keepdims=True)
    tri_rgb = np.sum(samp * w_q[..., None], axis=1) / w_sum
    tri_spill = np.sum(sp * w_q, axis=1) / w_sum[:, 0]

    # Multi-ring UV lookahead for triangles still carrying noticeable edge spill.
    dirty = np.flatnonzero(tri_spill > 0.25)
    if len(dirty) > 0:
        ang = np.linspace(0.0, 2.0 * np.pi, 8, endpoint=False)
        ca, sa = np.cos(ang), np.sin(ang)
        cent_uv = uvs[dirty].mean(axis=1)
        cx = np.round((cent_uv[:, 0] % 1.0) * (w - 1)).astype(np.int32)
        cy = np.round((cent_uv[:, 1] % 1.0) * (h - 1)).astype(np.int32)
        for rad in ring_radii_px:
            still = tri_spill[dirty] > 0.25
            if not np.any(still):
                break
            sub_idx = dirty[still]
            sx = cx[still][:, None] + np.round(rad * ca[None, :]).astype(np.int32)
            sy = cy[still][:, None] + np.round(rad * sa[None, :]).astype(np.int32)
            sx = np.clip(sx, 0, w - 1)
            sy = np.clip(sy, 0, h - 1)
            ring_rgb = img[sy, sx]  # (M, 8, 3)
            ring_sp = _chroma_spill_score(ring_rgb, key_rgb)
            best_k = np.argmin(ring_sp, axis=1)
            best_sp = ring_sp[np.arange(len(sub_idx)), best_k]
            improve = best_sp + 0.08 < tri_spill[sub_idx]
            if np.any(improve):
                upd = sub_idx[improve]
                tri_rgb[upd] = ring_rgb[improve, best_k[improve]]
                tri_spill[upd] = best_sp[improve]

    if is_srgb:
        tri_rgb = srgb_to_linear(tri_rgb)
    return tri_rgb, tri_spill


def calibrate_key_vector_linear(all_tri_rgb, keyed_mask, *, fallback_key=(0.22, 0.92, 0.22),
                                is_srgb=False, key_is_srgb=True):
    """Calibrate linear chroma-key vector ``K`` using robust median over high-confidence keyed faces."""
    fb = np.clip(np.asarray(fallback_key, dtype=np.float64)[:3], 0.0, 1.0)
    if key_is_srgb:
        fb = srgb_to_linear(fb)
    if all_tri_rgb is None or len(all_tri_rgb) == 0 or keyed_mask is None or not np.any(keyed_mask):
        return fb
    sel = np.clip(np.asarray(all_tri_rgb, dtype=np.float64)[keyed_mask], 0.0, 1.0)
    if is_srgb:
        sel = srgb_to_linear(sel)
    if len(sel) < 4:
        return fb
    # Filter to upper saturation quartile so dark shadowed mannequin triangles don't pull K.
    cmax = np.max(sel, axis=1)
    cmin = np.min(sel, axis=1)
    sat = (cmax - cmin) / np.maximum(cmax, 1e-4)
    p60 = float(np.percentile(sat, 60))
    pure = sel[sat >= p60]
    return np.median(pure if len(pure) >= 3 else sel, axis=0)


def linear_alpha_spill_unmix(hair_rgb_linear, key_rgb_linear, *, strength=0.90, clean_prior=None):
    """Stage 2: calibrated linear alpha-spill unmixing with local clean-hair prior ``H_0``.

    Solves ``alpha = clamp(((C - H_0) . (K - H_0)) / (||K - H_0||^2 + eps), 0, 1)`` and recovers
    ``H_hat = (C - alpha * K) / max(1 - alpha, eps)``. When ``alpha`` approaches 1, confidence
    collapses so Stage 3 geodesic chromaticity propagation reconstructs the sample from neighbors.
    Returns ``(unmixed_rgb (N, 3), alpha (N,), confidence (N,))``.
    """
    c = np.clip(np.asarray(hair_rgb_linear, dtype=np.float64), 0.0, 1.0)
    n = len(c)
    if n == 0:
        return c.copy(), np.zeros(0, dtype=np.float64), np.ones(0, dtype=np.float64)
    k = np.clip(np.asarray(key_rgb_linear, dtype=np.float64)[:3], 0.0, 1.0)
    st = float(np.clip(strength, 0.0, 1.0))
    if st <= 1e-6 or float(k.max() - k.min()) < 0.08:
        return c.copy(), np.zeros(n, dtype=np.float64), np.ones(n, dtype=np.float64)

    sp = _chroma_spill_score(c, k)
    if clean_prior is not None:
        h0 = np.clip(np.asarray(clean_prior, dtype=np.float64), 0.0, 1.0)
        if h0.ndim == 1:
            h0 = np.broadcast_to(h0[None, :], (n, 3))
    else:
        p25 = float(np.percentile(sp, 25))
        clean_mask = sp <= max(p25, 0.12)
        h0_vec = np.median(c[clean_mask], axis=0) if np.any(clean_mask) else np.median(c, axis=0)
        h0 = np.broadcast_to(h0_vec[None, :], (n, 3))

    diff_kh = k[None, :] - h0
    denom = np.sum(diff_kh * diff_kh, axis=1) + 1e-5
    num = np.sum((c - h0) * diff_kh, axis=1)
    raw_alpha = np.clip(num / denom, 0.0, 0.98)
    # Gate unmixing by spill detection so naturally bright/greenish-grey reflections aren't over-shifted.
    gate = np.clip((sp - 0.05) / 0.30, 0.0, 1.0)
    alpha = np.clip(raw_alpha * gate * st, 0.0, 0.96)

    # Collapse confidence smoothly when contamination nears 1.
    conf = np.clip((1.0 - alpha) ** 2, 0.0, 1.0)
    unmixed = np.clip((c - alpha[:, None] * k[None, :]) / np.maximum(1.0 - alpha[:, None], 0.12), 0.0, 1.0)
    # Blend toward clean prior where alpha is extreme (>0.82) before graph inpainting refines it.
    extreme = np.clip((alpha - 0.78) / 0.18, 0.0, 1.0)[:, None]
    out = unmixed * (1.0 - extreme) + h0 * extreme
    return np.clip(out, 0.0, 1.0), alpha, conf


def geodesic_chromaticity_inpaint(verts, tris, tri_rgb_linear, confidence, *,
                                  region_ids=None, passes=5):
    """Stage 3: 5-pass welded-graph chromaticity propagation preserving local luminance.

    Never bleeds across different ``region_ids`` (e.g., mustache vs beard) or sharply opposed
    face normals. Returns ``(repaired_rgb (T, 3), residual_contaminated_frac)``.
    """
    c = np.clip(np.asarray(tri_rgb_linear, dtype=np.float64), 0.0, 1.0)
    conf = np.clip(np.asarray(confidence, dtype=np.float64), 0.0, 1.0)
    nt = len(tris)
    if nt == 0 or len(c) != nt:
        return c.copy(), 0.0

    # Separate luminance and chromaticity (r, g, b normalized by L1 sum).
    luma = 0.2126 * c[:, 0] + 0.7152 * c[:, 1] + 0.0722 * c[:, 2]
    csum = np.maximum(c.sum(axis=1, keepdims=True), 1e-5)
    chroma0 = c / csum

    # Build welded undirected triangle-edge graph (vectorized).
    wv, wt, _ = weld_coincident_vertices(verts, tris)
    p0, p1, p2 = wv[wt[:, 0]], wv[wt[:, 1]], wv[wt[:, 2]]
    cent = (p0 + p1 + p2) / 3.0
    cross = np.cross(p1 - p0, p2 - p0)
    nrm = cross / np.maximum(np.linalg.norm(cross, axis=1, keepdims=True), 1e-12)

    edge_map = {}
    src_l, dst_l = [], []
    for ti in range(nt):
        a, b, d = int(wt[ti, 0]), int(wt[ti, 1]), int(wt[ti, 2])
        for u, v in ((a, b), (b, d), (d, a)):
            if u == v:
                continue
            ek = (u, v) if u < v else (v, u)
            prev = edge_map.get(ek)
            if prev is None:
                edge_map[ek] = ti
            else:
                src_l.append(prev)
                dst_l.append(ti)
    if not src_l:
        return c.copy(), float(np.mean(conf < 0.35))

    u_idx = np.asarray(src_l, dtype=np.int32)
    v_idx = np.asarray(dst_l, dtype=np.int32)
    ndot = np.sum(nrm[u_idx] * nrm[v_idx], axis=1)
    keep = ndot > 0.25  # Prevent bleeding across opposite sides of lips/shells.
    if region_ids is not None and len(region_ids) == nt:
        reg = np.asarray(region_ids, dtype=np.int32)
        keep = keep & (reg[u_idx] == reg[v_idx])
    u_idx, v_idx, ndot = u_idx[keep], v_idx[keep], ndot[keep]
    if len(u_idx) == 0:
        return c.copy(), float(np.mean(conf < 0.35))

    dist = np.linalg.norm(cent[u_idx] - cent[v_idx], axis=1)
    med_d = max(float(np.median(dist)), 1e-5)
    w_edge = np.exp(-dist / (2.0 * med_d)) * np.clip(ndot, 0.25, 1.0)

    # Directed edge arrays for vectorized bincount relaxation.
    e_from = np.concatenate([u_idx, v_idx])
    e_to = np.concatenate([v_idx, u_idx])
    e_w = np.concatenate([w_edge, w_edge])

    chroma = chroma0.copy()
    cur_conf = conf.copy()
    lam = np.power(conf, 2.0) * 4.0  # High-confidence samples stay tightly anchored.

    for _ in range(max(1, int(passes))):
        msg_w = e_w * (0.15 + 0.85 * cur_conf[e_from])
        w_tot = lam + np.bincount(e_to, weights=msg_w, minlength=nt)
        w_tot = np.maximum(w_tot, 1e-8)
        nxt = np.empty_like(chroma)
        for ch in range(3):
            acc = lam * chroma0[:, ch] + np.bincount(e_to, weights=msg_w * chroma[e_from, ch], minlength=nt)
            nxt[:, ch] = acc / w_tot
        nxt /= np.maximum(nxt.sum(axis=1, keepdims=True), 1e-6)
        chroma = nxt
        # Confidence propagates from reliable interior outward.
        nbr_c = np.bincount(e_to, weights=msg_w * cur_conf[e_from], minlength=nt) / np.maximum(
            np.bincount(e_to, weights=msg_w, minlength=nt), 1e-8
        )
        cur_conf = np.maximum(cur_conf, 0.80 * nbr_c)

    # Reconstruct linear RGB preserving original luminance.
    chroma_luma = np.maximum(0.2126 * chroma[:, 0] + 0.7152 * chroma[:, 1] + 0.0722 * chroma[:, 2], 1e-4)
    rebuilt = np.clip(chroma * (luma / chroma_luma)[:, None], 0.0, 1.0)
    # Blend only where initial sample had spill.
    blend = np.clip(1.0 - conf, 0.0, 1.0)[:, None]
    out = np.clip(c * (1.0 - blend) + rebuilt * blend, 0.0, 1.0)
    residual_bad = float(np.mean(cur_conf < 0.35))
    return out, round(residual_bad, 4)


def run_three_stage_despill(hair_verts, hair_tris, hair_rgb, *,
                            all_tri_rgb=None, keyed_mask=None, key_rgb=(0.22, 0.92, 0.22),
                            strength=0.90, is_srgb=False, all_tri_is_srgb=None, key_is_srgb=True,
                            region_ids=None, passes=5):
    """Run calibrated linear unmixing + 5-pass geodesic chromaticity inpainting on hair triangles."""
    if hair_rgb is None or len(hair_rgb) == 0:
        return None, {"residual_contaminated_frac": 0.0, "mean_alpha": 0.0}
    raw = np.clip(np.asarray(hair_rgb, dtype=np.float64), 0.0, 1.0)
    lin = srgb_to_linear(raw) if is_srgb else raw
    all_srgb = bool(is_srgb) if all_tri_is_srgb is None else bool(all_tri_is_srgb)
    k_lin = calibrate_key_vector_linear(
        all_tri_rgb, keyed_mask, fallback_key=key_rgb, is_srgb=all_srgb, key_is_srgb=key_is_srgb,
    )
    unmixed, alpha, conf = linear_alpha_spill_unmix(lin, k_lin, strength=strength)
    repaired, residual = geodesic_chromaticity_inpaint(
        hair_verts, hair_tris, unmixed, conf, region_ids=region_ids, passes=passes,
    )
    return repaired, {
        "calibrated_key_linear": [round(float(v), 4) for v in k_lin],
        "mean_alpha": round(float(alpha.mean()), 4),
        "max_alpha": round(float(alpha.max()), 4),
        "residual_contaminated_frac": residual,
    }
