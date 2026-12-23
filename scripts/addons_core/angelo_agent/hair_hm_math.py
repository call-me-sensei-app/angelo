# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python & lazy-NumPy engine for Proxy-Free Hair Normals, HM Maps & Live Ring Studio (NO_NUMPY_OK at import).

Implements:
1. Proxy-free custom hair normal computation across arbitrary hair meshes (HYBRID_ANIME,
   SPHERICAL_DOME, CYLINDER_FLOW, STRAND_SMOOTH) with per-face hemisphere safety guards.
2. Selective per-strand normal fix/smooth/flip/dome-push editing.
3. Multi-channel Anime Hair HM Map generation (R: shadow threshold/offset + painted HM overlay,
   G: per-strand comb tangent shift, B: cavity/parting ring gate) + grayscale lilToon mask.
4. Vectorized Live Ring procedural evaluator supporting 5 shapes (ZIGZAG, WAVE, SOFT_ARC,
   DOUBLE_BAND, CRYSTAL) and stacked Ring Layers for instant A/B lookdev comparison.
"""

import math

from .hair_hm_math_helpers import (
    _build_local_uv_grids,
    _np,
    _resample_rgba,
    _triangle_wave,
    composite_ring_layers,
    evaluate_ring_layer,
)
from .hair_hm_spec import (
    NORMAL_MODES,
    RING_BLENDS,
    RING_SHAPES,
    STRAND_FIX_ACTIONS,
    normalize_ring_layer,
)
from .hair_strand_math import v_add, v_cross, v_dot, v_len, v_norm, v_scale, v_sub
from .hair_texture_v2_math import (
    _anisotropic_2d,
    _value_noise_1d,
    compute_vertex_normals,
    compute_vertex_soft_bake,
    rasterize_vertex_scalar_to_uv,
)


def _lerp_vec(a, b, t):
    w = max(0.0, min(1.0, float(t)))
    return (
        a[0] + (b[0] - a[0]) * w,
        a[1] + (b[1] - a[1]) * w,
        a[2] + (b[2] - a[2]) * w,
    )


def _ellipsoid_outward(pos, center, radii):
    dx = (pos[0] - center[0]) / max(1e-4, radii[0] * radii[0])
    dy = (pos[1] - center[1]) / max(1e-4, radii[1] * radii[1])
    dz = (pos[2] - center[2]) / max(1e-4, radii[2] * radii[2])
    return v_norm((dx, dy, dz), (0.0, -1.0, 0.0))


def _poly_normals(verts, faces):
    out = []
    for f in faces:
        if len(f) < 3:
            out.append((0.0, -1.0, 0.0))
            continue
        p0, p1, p2 = verts[f[0]], verts[f[1]], verts[f[2]]
        n = v_cross(v_sub(p1, p0), v_sub(p2, p0))
        out.append(v_norm(n, (0.0, -1.0, 0.0)))
    return out


def compute_hair_normals(
    verts,
    faces,
    analysis,
    *,
    mode="HYBRID_ANIME",
    dome_mix=0.72,
    strand_smooth=0.55,
    tip_preserve=0.40,
    face_guard_dot=0.08,
):
    """Compute proxy-free custom per-loop anime hair normals on any hair mesh.

    Returns ``{"loop_normals": [(nx, ny, nz), ...], "metrics": {...}}`` ordered by face loop order.
    Guarantees every output normal is unit-length (error <= 1e-5) and respects hemisphere safety
    against each polygon's geometric normal so interior/back faces of closed strands never invert.
    """
    md = str(mode or "HYBRID_ANIME").upper()
    if md not in NORMAL_MODES:
        raise ValueError(f"compute_hair_normals: unknown mode '{mode}'")

    n_v = len(verts)
    orig_v_nrm = compute_vertex_normals(verts, faces)
    poly_nrm = _poly_normals(verts, faces)
    hc, hr = analysis.head_center, analysis.head_radii

    # Build per-vertex strand context: (v_frac, T_frame, N_frame, B_frame)
    v_ctx = {}
    for strand in analysis.strands:
        tot_arc = max(1e-5, strand.length)
        n_rings = len(strand.rings)
        for ri, ring in enumerate(strand.rings):
            v_frac = (
                strand.arc_lengths[ri] / tot_arc
                if ri < len(strand.arc_lengths)
                else (ri / float(max(1, n_rings - 1)))
            )
            frame = strand.frames[ri] if ri < len(strand.frames) else strand.root_frame
            for vi in ring:
                if vi not in v_ctx:
                    v_ctx[vi] = (v_frac, frame)
        if strand.tip_kind == "APEX" and strand.tip_vertex >= 0 and strand.frames:
            v_ctx.setdefault(strand.tip_vertex, (1.0, strand.frames[-1]))

    # Compute target smooth normal per vertex
    d_mix = max(0.0, min(1.0, float(dome_mix)))
    s_sm = max(0.0, min(1.0, float(strand_smooth)))
    t_pres = max(0.0, min(1.0, float(tip_preserve)))
    guard = max(0.0, min(0.5, float(face_guard_dot)))

    target_v_nrm = [None] * n_v
    for vi, p in enumerate(verts):
        orig = orig_v_nrm[vi]
        dome = _ellipsoid_outward(p, hc, hr)
        ctx = v_ctx.get(vi)
        if ctx is None:
            # Unresolved / accessory fallback: gentle dome blend
            target_v_nrm[vi] = v_norm(_lerp_vec(orig, dome, d_mix * 0.5), orig)
            continue
        v_frac, (t_vec, n_vec, _b_vec) = ctx
        if md == "SPHERICAL_DOME":
            tgt = v_norm(_lerp_vec(orig, dome, d_mix), dome)
        elif md == "CYLINDER_FLOW":
            # Project dome normal orthogonal to strand tangent for silky cylindrical specular sweep
            proj = v_sub(dome, v_scale(t_vec, v_dot(dome, t_vec)))
            cyl = v_norm(proj, n_vec)
            tgt = v_norm(_lerp_vec(orig, cyl, max(d_mix, s_sm)), cyl)
        elif md == "STRAND_SMOOTH":
            # Smooth cross-section normal aligned with transported outward frame normal
            tgt = v_norm(_lerp_vec(orig, n_vec, s_sm), n_vec)
        else:
            # HYBRID_ANIME: smooth dome near crown/mid-head, crisp strand-guided separation at tips/bangs
            strand_n = v_norm(_lerp_vec(orig, n_vec, s_sm), n_vec)
            w_dome = d_mix * max(0.0, 1.0 - t_pres * (v_frac ** 1.3))
            tgt = v_norm(_lerp_vec(strand_n, dome, w_dome), strand_n)
        target_v_nrm[vi] = tgt

    loop_normals = []
    guarded_count = 0
    max_len_err = 0.0
    for fi, f in enumerate(faces):
        pn = poly_nrm[fi]
        for vi in f:
            orig = orig_v_nrm[vi]
            tgt = target_v_nrm[vi]
            # Hemisphere safety guard: keep exterior custom normals from inverting closed interior faces
            if v_dot(pn, tgt) <= guard:
                guarded_count += 1
                if v_dot(pn, orig) > guard:
                    out_n = orig
                else:
                    out_n = v_norm(_lerp_vec(orig, pn, 0.5), pn)
            else:
                out_n = tgt
            out_n = v_norm(out_n, pn)
            err = abs(v_len(out_n) - 1.0)
            if err > max_len_err:
                max_len_err = err
            loop_normals.append(out_n)

    return {
        "loop_normals": loop_normals,
        "metrics": {
            "mode": md,
            "loop_count": len(loop_normals),
            "strand_count": len(analysis.strands),
            "backface_guarded_loops": guarded_count,
            "unit_len_err_max": round(max_len_err, 6),
        },
    }


def fix_strand_normals(
    verts,
    faces,
    current_loop_normals,
    analysis,
    *,
    target_strand_ids=None,
    target_face_indices=None,
    action="RECOMPUTE",
    strength=0.75,
):
    """Selectively fix, smooth, flip, or dome-push custom loop normals on chosen strands/faces."""
    act = str(action or "RECOMPUTE").upper()
    if act not in STRAND_FIX_ACTIONS:
        raise ValueError(f"fix_strand_normals: unknown action '{action}'")

    total_loops = sum(len(f) for f in faces)
    if len(current_loop_normals) != total_loops:
        base_v = compute_vertex_normals(verts, faces)
        normals = [base_v[vi] for f in faces for vi in f]
    else:
        normals = [v_norm(n, (0.0, -1.0, 0.0)) for n in current_loop_normals]

    # Resolve target face set
    face_set = set(int(i) for i in (target_face_indices or ()) if 0 <= int(i) < len(faces))
    strand_by_face = {}
    wanted_sids = set(target_strand_ids or ())
    for s in analysis.strands:
        for fi in s.face_indices:
            strand_by_face[fi] = s
            if wanted_sids and s.strand_id in wanted_sids:
                face_set.add(fi)
    if not face_set:
        # If neither strand_ids nor faces were filtered, affect all analyzed strands
        face_set = set(strand_by_face.keys()) if strand_by_face else set(range(len(faces)))

    poly_nrm = _poly_normals(verts, faces)
    hc, hr = analysis.head_center, analysis.head_radii
    w = max(0.0, min(1.0, float(strength)))

    # Build face -> loop start offset map
    face_offsets = []
    off = 0
    for f in faces:
        face_offsets.append(off)
        off += len(f)

    # Precompute vertex-averaged normals across target faces for SMOOTH action
    smooth_v = {}
    if act == "SMOOTH":
        acc = {}
        for fi in face_set:
            lo = face_offsets[fi]
            for k, vi in enumerate(faces[fi]):
                cur = normals[lo + k]
                prev = acc.get(vi)
                acc[vi] = cur if prev is None else v_add(prev, cur)
        for vi, svec in acc.items():
            smooth_v[vi] = v_norm(svec, (0.0, -1.0, 0.0))

    affected_loops = 0
    for fi in sorted(face_set):
        lo = face_offsets[fi]
        pn = poly_nrm[fi]
        strand = strand_by_face.get(fi)
        strand_n = strand.root_frame[1] if (strand is not None and strand.root_frame) else pn
        for k, vi in enumerate(faces[fi]):
            cur = normals[lo + k]
            if act == "FLIP":
                nxt = (-cur[0], -cur[1], -cur[2])
            elif act == "SMOOTH":
                nxt = v_norm(_lerp_vec(cur, smooth_v.get(vi, cur), w), cur)
            elif act == "DOME_PUSH":
                dome = _ellipsoid_outward(verts[vi], hc, hr)
                cand = v_norm(_lerp_vec(cur, dome, w), dome)
                nxt = cand if v_dot(pn, cand) > 0.05 else cur
            else:
                # RECOMPUTE: align cleanly to strand's transported outward normal (hemisphere safe)
                cand = v_norm(_lerp_vec(cur, strand_n, w), strand_n)
                nxt = cand if v_dot(pn, cand) > 0.05 else pn
            normals[lo + k] = v_norm(nxt, pn)
            affected_loops += 1

    return {
        "loop_normals": normals,
        "metrics": {
            "action": act,
            "affected_faces": len(face_set),
            "affected_loops": affected_loops,
        },
    }


def generate_hm_map(
    width,
    height,
    verts,
    faces,
    face_uvs,
    analysis,
    *,
    strand_boxes=None,
    shadow_bias=0.50,
    crevice_strength=0.42,
    edge_shadow=0.30,
    root_shadow=0.18,
    tip_lift=0.08,
    comb_freq=18.0,
    seed=7,
    ao_samples=10,
    raycast_fn=None,
    hm_overlay_rgba=None,
):
    """Generate a 4-channel Anime Hair HM Map + grayscale lilToon Shadow Mask.

    Channels:
    * **R (Shadow Threshold / Offset)**: ``<0.5`` enters cel shadow earlier, ``>0.5`` stays lit longer.
    * **G (Ring Tangent Shift)**: per-strand anisotropic shift breaking highlight rings organically.
    * **B (Highlight / Cavity Gate)**: suppresses rings inside deep cavities, roots, and collapsed tips.
    * **A**: ``1.0``.
    """
    np = _np()
    w, h = int(width), int(height)
    local_u, local_v, strand_seed, _chart_mask = _build_local_uv_grids(np, w, h, strand_boxes)

    # 1. Per-vertex inter-strand crevice occlusion rasterized into UV
    bake = compute_vertex_soft_bake(
        verts, faces,
        head_center=analysis.head_center, head_radii=analysis.head_radii,
        ao_samples=ao_samples, shadow_floor=0.15, crown_darken=0.16,
        raycast_fn=raycast_fn,
    )
    if face_uvs:
        ao_map = rasterize_vertex_scalar_to_uv(w, faces, face_uvs, bake["ao"], default_val=0.82)
        if ao_map.shape != (h, w):
            ao_map = _resample_rgba(np, np.repeat(ao_map[..., None], 4, axis=-1), h, w)[..., 0]
    else:
        ao_map = np.full((h, w), 0.82, dtype=np.float32)

    # 2. Strand edge-bevel shadow framing + root/crown depth + subtle anisotropic strand breakup
    edge_dist = np.minimum(local_u, 1.0 - local_u)
    edge_band = np.clip(1.0 - edge_dist / 0.14, 0.0, 1.0)
    edge_band = (edge_band * edge_band) * (1.0 - 0.30 * local_v)

    root_band = np.clip(1.0 - local_v / 0.22, 0.0, 1.0) ** 1.6
    tip_band = np.clip((local_v - 0.72) / 0.28, 0.0, 1.0) ** 1.4

    u_shifted = local_u + strand_seed * 0.13
    comb_fine = _anisotropic_2d(np, u_shifted, local_v, float(comb_freq), 2.5, int(seed) + 19)
    comb_coarse = _anisotropic_2d(np, u_shifted, local_v, max(4.0, float(comb_freq) * 0.42), 1.6, int(seed) + 43)

    # Channel R: Cel Shadow Threshold / Offset
    hm_r = (
        float(shadow_bias)
        + (ao_map - 0.62) * float(crevice_strength)
        - edge_band * float(edge_shadow)
        - root_band * float(root_shadow)
        + tip_band * float(tip_lift)
        + (comb_fine - 0.5) * 0.12
    )
    hm_r = np.clip(hm_r, 0.02, 0.98).astype(np.float32)

    # Composite artist-painted HM shadow/highlight strokes (if provided)
    if hm_overlay_rgba is not None:
        ov = _resample_rgba(np, np.asarray(hm_overlay_rgba, dtype=np.float32), h, w)
        ov_w = np.clip(ov[..., 3], 0.0, 1.0)
        hm_r = np.clip(hm_r * (1.0 - ov_w) + ov[..., 0] * ov_w, 0.02, 0.98).astype(np.float32)

    # Channel G: Per-strand comb shift offset (centered at 0.5)
    hm_g = np.clip(0.5 + (0.6 * comb_coarse + 0.4 * comb_fine - 0.5) * 0.72, 0.0, 1.0).astype(np.float32)

    # Channel B: Highlight / Angel-Ring gate (suppresses inside deep crevices, parting roots, & very tips)
    ao_gate = np.clip((ao_map - 0.24) / 0.42, 0.0, 1.0)
    root_gate = np.clip((local_v - 0.04) / 0.12, 0.0, 1.0)
    tip_gate = np.clip((0.97 - local_v) / 0.12, 0.0, 1.0)
    edge_gate = np.maximum(0.0, np.sin(np.clip(local_u, 0.0, 1.0) * math.pi)) ** 0.30
    hm_b = np.clip(ao_gate * root_gate * tip_gate * edge_gate, 0.0, 1.0).astype(np.float32)

    hm_rgba = np.empty((h, w, 4), dtype=np.float32)
    hm_rgba[..., 0] = hm_r
    hm_rgba[..., 1] = hm_g
    hm_rgba[..., 2] = hm_b
    hm_rgba[..., 3] = 1.0

    hm_gray = np.clip(hm_r * (0.78 + 0.22 * hm_b), 0.0, 1.0).astype(np.float32)
    nan_count = int(np.isnan(hm_rgba).sum() + np.isnan(hm_gray).sum())
    return {
        "hm_rgba": hm_rgba,
        "hm_gray": hm_gray,
        "ao_map": ao_map,
        "metrics": {
            "width": w,
            "height": h,
            "nan_count": nan_count,
            "r_min": round(float(hm_r.min()), 4),
            "r_max": round(float(hm_r.max()), 4),
            "r_mean": round(float(hm_r.mean()), 4),
        },
    }
