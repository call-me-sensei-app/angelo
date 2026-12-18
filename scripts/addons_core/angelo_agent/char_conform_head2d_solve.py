# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified native-ROI layered 2D head Block-SPD ARAP solver with single rest state and pinned collar."""

import numpy as np

from . import (
    char_conform_ear3d as ear3d,
    char_conform_head2d_eyes as eyes,
    char_conform_head2d_feat as hfeat,
    char_conform_head2d_init as hinit,
    char_conform_head2d_metrics as hmet,
    char_conform_head2d_mouth as mouth,
    char_conform_head2d_surface as surface,
    char_conform_head_roi as hroi,
    char_conform_landmarks as lm_mod,
    char_conform_mesh3d as m3d,
    char_conform_sil2d as sil2d,
    char_conform_sil2d_lm as sil_lm,
    char_conform_sil2d_sdf as sdf_mod,
    char_conform_transfer as xfer,
    ref_board_overlay,
)


def _build_layered_head_sdfs(roi_masks, roi_covs, t_front, t_side):
    """Build decoupled front/back CRANIUM+JAW SDF, NECK SDF, full-exterior EAR SDF, and sharp SIDE SDF."""
    res = next(iter(roi_masks.values())).shape[0]
    layers = {}
    if t_front is not None:
        mid_x, xx = float(t_front["mid_x"]), np.arange(res, dtype=np.float64)
        c_head, c_neck = np.zeros((res, res), dtype=np.float64), np.zeros((res, res), dtype=np.float64)
        r_ch, r_cr, r_jt = int(t_front["ry_chin"]), int(t_front["ry_crown"]), int(t_front["r_jaw_top"])
        has_jaw = t_front.get("front_jaw_conf", 0.0) >= 1.8 and bool(t_front.get("jaw_hw_px"))
        head_max_hw = max(float(np.max(t_front["hw_cran"][r_ch:min(res, r_cr + 1)])), 8.0)
        min_tip_px = max(2.0, 0.055 * head_max_hw)
        for ry in range(r_ch, min(res, r_cr + 1)):
            hw = float(t_front["hw_cran"][ry])
            if has_jaw and ry in t_front["jaw_hw_px"]:
                b = float(np.clip((r_jt - ry) / 4.0, 0.0, 1.0))
                hw = (1.0 - b) * hw + b * max(float(t_front["jaw_hw_px"][ry]), min_tip_px)
            if hw >= 0.5:
                c_head[ry] = np.clip((hw + 0.5) - np.abs(xx - mid_x), 0.0, 1.0)
        neck_width = hfeat.neck_half_widths(t_front)
        for ry in range(0, res):
            hw = float(neck_width[ry])
            if hw >= 0.5:
                c_neck[ry] = np.clip((hw + 0.5) - np.abs(xx - mid_x), 0.0, 1.0)
        if np.any(c_head >= 0.5):
            layers["head_front"] = sdf_mod.compute_coverage_sdf(c_head)
            layers["head_back"] = sdf_mod.compute_coverage_sdf(c_head[:, ::-1])
        if np.any(c_neck >= 0.5):
            layers["neck_front"] = sdf_mod.compute_coverage_sdf(c_neck)
            layers["neck_back"] = sdf_mod.compute_coverage_sdf(c_neck[:, ::-1])

    for vid in ("front", "back"):
        if vid in roi_covs:
            layers["full_" + vid] = sdf_mod.compute_coverage_sdf(roi_covs[vid])

    s_l, s_r = roi_covs.get("left"), roi_covs.get("right")
    c_can = None
    if s_l is not None and s_r is not None:
        ml, mr = s_l >= 0.5, (s_r[:, ::-1]) >= 0.5
        siou = float(np.count_nonzero(ml & mr)) / float(max(int(np.count_nonzero(ml | mr)), 1))
        c_can = 0.5 * (s_l + s_r[:, ::-1]) if siou >= 0.96 else s_l
    elif s_l is not None:
        c_can = s_l
    elif s_r is not None:
        c_can = s_r[:, ::-1]
    if c_can is not None:
        if s_l is not None: layers["side_left"] = sdf_mod.compute_coverage_sdf(c_can)
        if s_r is not None: layers["side_right"] = sdf_mod.compute_coverage_sdf(c_can[:, ::-1])
        # Decoupled infinite-column NECK side layer: anterior throat follows exact curve then recedes behind diagonal jawline!
        if t_side is not None:
            r_cv, r_np = int(t_side["ry_cerv"]), int(t_side["ry_nape"])
            c_ns = c_can.copy()
            x_cv, x_np_top = float(t_side["ant"][r_cv]), float(t_side["post"][r_np])
            w_px_s = float(t_side["w_px"])
            x_gn = float(np.clip(x_cv - max(0.0, float(t_side["y_gonion"]) - float(t_side["y_cerv"])) / max(w_px_s, 1e-6), x_np_top + 4.0, x_cv))
            r_gn = int(np.clip(r_cv + int(round((float(t_side["z_gonion"]) - float(t_side["z_cerv"])) / max(w_px_s, 1e-6))), r_cv + 4, res - 1))
            xx = np.arange(res, dtype=np.float64)
            r_clip0 = min(r_cv, int(t_side["ry_men"]))
            for ry in range(r_clip0, res):
                if ry <= r_cv:
                    xa = min(float(t_side["ant"][ry]), x_cv)
                else:
                    tn = float(np.clip((ry - r_cv) / float(max(r_gn - r_cv, 1)), 0.0, 1.0))
                    xa = x_cv + (x_gn - x_cv) * (0.45 * tn)
                xp = float(t_side["post"][ry]) if ry <= r_np else x_np_top
                if xa > xp + 1.0:
                    c_ns[ry] = np.clip(np.minimum(xa + 0.5 - xx, xx - (xp - 0.5)), 0.0, 1.0)
            if np.any(c_ns >= 0.5):
                if s_l is not None: layers["neck_side_left"] = sdf_mod.compute_coverage_sdf(c_ns)
                if s_r is not None: layers["neck_side_right"] = sdf_mod.compute_coverage_sdf(c_ns[:, ::-1])
    return layers


def _diffuse_disp_into_mask(disp, mask, edges, steps=24):
    """Harmonic Jacobi diffusion of ``disp`` from ``~mask`` into ``mask`` (carries deep mouth/eye bags with ZERO lag!)."""
    out = disp.copy()
    if not len(edges) or not np.any(mask) or steps <= 0:
        return out
    n = len(disp)
    u, w = edges[:, 0], edges[:, 1]
    deg = (np.bincount(u, minlength=n) + np.bincount(w, minlength=n)).astype(np.float64)
    inv_d = np.where(deg > 0.0, 1.0 / np.maximum(deg, 1.0), 0.0)
    idx = np.flatnonzero(mask & (deg > 0.0))
    uw, wu = np.concatenate((u, w)), np.concatenate((w, u))
    for _ in range(steps):
        src = out[wu]
        out[idx] = np.column_stack([np.bincount(uw, weights=src[:, c], minlength=n)[idx] for c in range(out.shape[1])]) * inv_d[idx, None]
    return out


def _seat_chin(verts, skin, lock, side, pivot_x):
    """Seat the foremost chin on the bottom edge of its last covered pixel."""
    if side is None:
        return verts
    height = side["z_crown"] - side["z_men"]
    depth = side["y_cerv"] - side["y_pog"]
    if height <= 0.0 or depth < 0.05 * height:
        return verts
    dz = (verts[:, 2] - side["z_men"]) / height
    dy = (verts[:, 1] - side["y_pog"]) / depth
    dx = np.abs(verts[:, 0] - pivot_x) / height
    chin = skin & (dy < 0.5) & (dx < 0.12) & (np.abs(dz) < 0.10)
    if not np.any(chin):
        return verts
    # Where the neck overlaps the jaw, the projected rim loses the chin
    # sample. Do not chase a missing chin or a large crop mismatch.
    delta = -0.5 * side["w_px"] - height * dz[chin].min()
    if abs(delta) > min(3.0 * side["w_px"], 0.025 * height):
        return verts
    weight = (1.0 - hinit._smoothstep(dx, 0.04, 0.18)) * (1.0 - hinit._smoothstep(dy, 0.35, 0.95))
    weight *= (1.0 - hinit._smoothstep(np.abs(dz), 0.025, 0.12)) * (1.0 - lock)
    out = verts.copy()
    out[:, 2] += delta * weight
    return out


def _contain_mouth(verts, tris, edges, cavities, ears, neck, lock, side, pivot_x):
    """Keep the inner mouth behind the fitted lip and the narrowing jaw walls."""
    if side is None or not np.any(cavities):
        return verts
    height = side["z_crown"] - side["z_men"]
    if height <= 0.0:
        return verts
    rel = (verts - (pivot_x, side["y_cerv"], side["z_men"])) / height
    inside = (cavities & ~ears & ~neck & (lock < 0.99) & (verts[:, 2] < side["z_nose"])
              & (rel[:, 2] > -0.04) & (rel[:, 1] < 0.08))
    idx = np.flatnonzero(inside)
    if not len(idx):
        return verts
    skin = ~(cavities | ears | neck)
    shell = tris[skin[tris].all(axis=1)]
    shell = shell[(rel[shell, 2].min(axis=1) < 0.42) & (rel[shell, 1].min(axis=1) < 0.20)]
    # Sample only the exterior. An open lip or off-grid ray gives no
    # constraint. Reject hits on the far wall of a cavity.
    res, half = 192, 0.42
    disp = np.zeros_like(verts)
    for view in ("front", "left", "right"):
        right, up, normal = ref_board_overlay._VIEW_BASES[view]
        _, depth, tri_id = hmet.rasterize_ortho_zbuf(rel, shell, view, np.zeros(3), half, res)
        depth[tri_id < 0] = 10.0
        px, py = ((rel[idx] @ np.array([right, up]).T + half) * ((res - 1) / (2 * half))).T
        limit = sdf_mod._bilinear_sample(depth, px, py)
        step = rel[idx] @ normal - limit + 0.014
        valid = (px >= 0) & (py >= 0) & (px < res - 1) & (py < res - 1) & (step > 0) & (step < 0.07)
        disp[idx[valid]] -= step[valid, None] * normal
    if not np.any(disp):
        return verts
    # Spread pressure to neighbouring interior vertices without moving the
    # external outline, pulling on the collar or relaxing the original bound.
    weight = inside * (1.0 - lock)
    for _ in range(6):
        smooth = hinit._laplacian_smooth_weighted(disp, edges, weight, steps=1, lam=0.70, preserve_volume=False)
        disp = np.where(np.abs(smooth) > np.abs(disp), smooth, disp)
    return verts + height * disp * weight[:, None]


def _fair_cheeks(verts, edges, skin, cavities, lock, pivot_x, side, source_side, front):
    """Relax ridges outside the lips when a flatter profile replaces strong source relief."""
    if not side or not source_side or not front or not front.get("mouth_curve"):
        return verts
    height = side["z_crown"] - side["z_men"]
    src_height = source_side["z_crown"] - source_side["z_men"]
    if min(height, src_height) <= 0.0 or not len(edges):
        return verts
    prominence = source_side["lip_prom_m"] / src_height
    if prominence < 0.01:
        return verts
    ratio = (side["lip_prom_m"] / height) / prominence
    amount = 1.0 - hinit._smoothstep(ratio, 0.30, 0.75)
    if amount <= 0.0:
        return verts
    x, y, z = ((verts - (pivot_x, side["y_nose"], side["z_men"])) / height).T
    nose = (side["z_nose"] - side["z_men"]) / height
    mouth_z, rise, radius = front["mouth_curve"]
    lip_z = mouth_z + rise * np.minimum(np.abs(x) / radius, 1.0) ** 2
    ramp = hinit._smoothstep
    protect = ~skin | cavities
    weight = (1.0 - hinit._diffuse_mask(protect, edges, len(verts), steps=3)) ** 2
    weight *= ramp(z, 0.025, 0.12) * (1.0 - ramp(z, nose + 0.028, nose + 0.146))
    weight *= ramp(np.abs(x), 0.008, 0.075) * (1.0 - ramp(np.abs(x), 0.22, 0.34))
    weight *= (1.0 - ramp(y, 0.28, 0.44)) * (1.0 - lock) * ~protect
    weight *= 1.0 - np.exp(-(((z - lip_z) / 0.028) ** 2 + (x / radius) ** 6))
    smooth = hinit._laplacian_smooth_weighted(verts, edges, weight, steps=20, preserve_volume=False)
    return verts + 0.70 * amount * (smooth - verts)


def _facial_protection(rest, tris, neck, lock):
    """Find openings on the connected mesh before excluding the neck.

    Removing neck triangles first invents a boundary below the ears and
    pins a strip of otherwise continuous skin through the jaw.
    """
    protection = m3d.classify_protected_vertices(rest, tris, region="HEAD")
    protection[neck | (lock >= 0.1)] = 0.0
    return protection


def solve_head_2d(
    sub_v, sub_t, roi_masks, roi_covs, roi_luma, center_h, half_ext_h, *,
    sub_v_ref=None, pivot_x=0.0, symmetry_x=True, preserve_loops=True, stiffness=1.0, iterations=4,
    collar_lock=None, collar_mask=None, is_full_body=True, z_eval_min=None, pins=(), front_entry=None,
):
    """Unified high-res layered 2D head solve on ``(sub_v, sub_t)`` with single rest state and pinned collar."""
    sv = np.asarray(sub_v, dtype=np.float64).reshape(-1, 3)
    svr = np.asarray(sub_v_ref, dtype=np.float64).reshape(-1, 3) if (sub_v_ref is not None and len(sub_v_ref) == len(sv)) else sv
    st = np.asarray(sub_t, dtype=np.int64).reshape(-1, 3)
    n = len(sv)
    res_h = next(iter(roi_masks.values())).shape[0]
    lw = np.clip(np.asarray(collar_lock, dtype=np.float64).reshape(n), 0.0, 1.0) if collar_lock is not None else np.zeros(n)
    edges = m3d.build_mesh_edges(st)

    f_tgt_m = roi_masks.get("front") if "front" in roi_masks else (roi_masks["back"][:, ::-1] if "back" in roi_masks else None)
    f_tgt_c = roi_covs.get("front") if "front" in roi_covs else (roi_covs["back"][:, ::-1] if "back" in roi_covs else None)
    f_tgt_l = roi_luma.get("front")  # A back silhouette gives width, never facial landmarks.
    s_tgt_m = roi_masks.get("left") if "left" in roi_masks else (roi_masks["right"][:, ::-1] if "right" in roi_masks else None)
    s_tgt_c = roi_covs.get("left") if "left" in roi_covs else (roi_covs["right"][:, ::-1] if "right" in roi_covs else None)
    s_tgt_l = roi_luma.get("left") if roi_luma.get("left") is not None else (roi_luma["right"][:, ::-1] if roi_luma.get("right") is not None else None)

    t_side = hfeat.extract_side_head_features(s_tgt_m, s_tgt_c, s_tgt_l, center_h, half_ext_h) if s_tgt_m is not None else None
    t_front = hfeat.extract_front_head_features(f_tgt_m, f_tgt_c, f_tgt_l, center_h, half_ext_h, side_feat=t_side) if f_tgt_m is not None else None
    if t_front is not None and f_tgt_l is not None:
        t_front.update(hroi.sample_front_features(front_entry, t_front, t_side))
        t_front.update(eyes.register_profile(t_front, t_side, s_tgt_l))

    # Build clean un-squashed start ``v_base`` by similarity-aligning un-distorted ``svr`` into ``sv``'s head frame
    # and smoothly blending into ``sv`` across the collar (eliminates inherited 320px body-pass face/eye/ear inversions!)
    v_base = sv.copy()
    free_h = lw < 0.05
    if sub_v_ref is not None and len(sub_v_ref) == n and int(np.count_nonzero(free_h)) >= 24:
        sc_a, R_a, t_a = lm_mod.umeyama_similarity(svr[free_h], sv[free_h])
        v_al = lm_mod.apply_similarity(svr, sc_a, R_a, t_a)
        v_base = (1.0 - lw[:, None]) * v_al + lw[:, None] * sv

    s_f_m, _, _ = hmet.rasterize_ortho_zbuf(v_base, st, "front", center_h, half_ext_h, res_h)
    s_l_m, _, _ = hmet.rasterize_ortho_zbuf(v_base, st, "left", center_h, half_ext_h, res_h)
    s_side = hfeat.extract_side_head_features(s_l_m, None, None, center_h, half_ext_h) if np.any(s_l_m) else None
    s_front = hfeat.extract_front_head_features(s_f_m, None, None, center_h, half_ext_h, side_feat=s_side) if np.any(s_f_m) else None

    src_ears, ear_mask, neck_mask, submental_mask, cran_mask, cav_mask = hinit.segment_head_parts(v_base, svr, st, edges, s_side, s_front, pivot_x)
    prot = _facial_protection(svr, st, neck_mask, lw) if preserve_loops else np.zeros(n)

    # Step A: Compute smooth injective part targets & solve fold-free Laplacian-coupled init!
    v_tgt, jaw_floor = hinit.compute_smooth_part_targets(
        v_base, t_side, t_front, s_side, s_front, edges,
        ear_mask, neck_mask, submental_mask, cran_mask, cav_mask,
        center_h, half_ext_h, res_h, pivot_x, lw,
    )
    # Step A: Uniform-edge harmonic init:
    # - Harmonically diffuse smooth outer-face displacement into cav_mask & ear_mask BEFORE CG solve
    #   so deep mouth/eye cavities translate in lockstep with lips/eyelids (ZERO corner lag spikes!)
    # - Never call per-vertex snapback (_damp_bad_geom) across a large global Step-A translation!
    edge_w0, rest_el0 = sil2d._compute_edge_weights(edges, v_base, np.zeros(n), lw, "PIN_WORLD")
    w_nk_init = hinit._diffuse_mask(neck_mask, edges, n, steps=4)
    seam_init = ((w_nk_init > 0.06) & (w_nk_init < 0.94)) | submental_mask
    d_tgt = np.where((lw >= 0.99)[:, None], sv, v_tgt) - v_base
    d_tgt = _diffuse_disp_into_mask(d_tgt, cav_mask | ear_mask, edges, steps=28)
    w_init = np.where(ear_mask, 0.0, np.where(seam_init, 0.12, np.where(cav_mask, 0.35, 2.2))) * (1.0 - lw) + 45.0 * lw
    H0 = np.zeros((n, 3, 3))
    H0[:, 0, 0] = w_init; H0[:, 1, 1] = w_init; H0[:, 2, 2] = w_init
    rhs0 = w_init[:, None] * d_tgt
    verts = v_base + sil2d._solve_block3_cg(n, edges, rhs0, H0, 1.45, edge_w0, max_iter=64)

    # Step B: Transfer UN-SQUASHED 3D source ears cleanly onto retargeted skull (use ear's own target edge lengths!)
    x_piv = float(t_front["x_mid_w"]) if t_front is not None else float(pivot_x)
    ear_groups = []
    if isinstance(src_ears, dict) and np.any(ear_mask):
        # A smooth outline gives an upper bound on lateral extent.
        half_width = None
        if t_front is not None:
            skull = t_front["hw_sm"][t_front["ry_chin"]:t_front["ry_crown"] + 1]
            half_width = float(np.max(skull)) * t_front["w_px"]
        verts_e, ear_mask_2, ear_groups = hinit.retarget_ears_head2d(
            verts, svr, src_ears, edges,
            front_ear_info=(t_front.get("ear_info") if t_front else None),
            half_width=half_width,
            side_ear_box=(t_side.get("side_ear_box") if t_side else None),
            pivot_x=x_piv, lock_weights=lw,
        )
        rest_el_b = np.where(ear_mask[edges[:, 0]] | ear_mask[edges[:, 1]], np.linalg.norm(verts_e[edges[:, 1]] - verts_e[edges[:, 0]], axis=1), rest_el0)
        verts = sil2d._damp_bad_geom(verts, verts_e, st, edges, rest_el_b)
        ear_mask = ear_mask | ear_mask_2

    # Keep a coherent deformation across the nostril walls and lip pockets.
    # Reverting individual vertices here can leave spikes behind a moving rim.
    skin = cran_mask & ~ear_mask
    candidate = hinit.adapt_face_relief(verts, edges, t_side, s_side, cran_mask, cav_mask, ear_mask, prot,
                                        x_piv, lw, t_front=t_front)
    tracking = eyes.supported_rims(verts, candidate, edges, cav_mask, ear_mask, t_side if s_side else None, t_front, x_piv, lw, pins)
    candidate = mouth.fit_mouth(candidate, v_base, st, s_side, t_side, t_front, x_piv, lw)
    candidate = _fair_cheeks(candidate, edges, skin, cav_mask, lw, x_piv, t_side, s_side, t_front)
    verts = xfer.repair_foldovers(verts, candidate, st, edges, lw, keep_facing=True)
    x_rest = verts.copy()
    v_sym_ref = svr.copy()
    v_sym_ref[:, 0] += x_piv - float(np.median(svr[:, 0]))
    mirror_cache = sil2d._build_mirror_cache(v_sym_ref) if symmetry_x else None
    if symmetry_x:
        v_sym = sil2d._apply_mirror_cache(verts, mirror_cache, x_piv, 0.75)
        v_sym = (1.0 - lw[:, None]) * v_sym + lw[:, None] * sv
        verts = sil2d._damp_bad_geom(verts, v_sym, st, edges, rest_el0)
        x_rest = verts.copy()

    edge_w, rest_elen = sil2d._compute_edge_weights(edges, x_rest, prot, lw, "PIN_WORLD")
    if len(edges) and np.any(submental_mask):
        edge_w[submental_mask[edges[:, 0]] | submental_mask[edges[:, 1]]] *= 0.35

    layers = _build_layered_head_sdfs(roi_masks, roi_covs, t_front, t_side)
    views_used = [vid for vid in ("front", "back", "left", "right") if vid in roi_masks]
    pair_w = {vid: (0.5 if sdf_mod._OPP_MAP.get(vid) in views_used else 1.0) for vid in views_used}
    v_axes = {vid: tuple(np.array(ax, dtype=np.float64) for ax in ref_board_overlay._VIEW_BASES[vid]) for vid in views_used}
    v_planes = {vid: np.outer(v_axes[vid][0], v_axes[vid][0]) + np.outer(v_axes[vid][1], v_axes[vid][1]) for vid in views_used}
    w_px = (2.0 * float(half_ext_h)) / float(max(1, res_h - 1))
    max_step_px = max(3.0, 0.045 * float(res_h))
    n_it = max(3, min(6, int(iterations) + 1))
    stiff = float(np.clip(stiffness, 0.25, 4.0))

    # Smooth transition mask right along neck-to-head junction (eliminates hard binary SDF shear creases!)
    w_nk_sm = hinit._diffuse_mask(neck_mask, edges, n, steps=2)
    nk_seam = (w_nk_sm > 0.12) & (w_nk_sm < 0.88) & (~ear_mask)
    # A vertex barely inside the neck partition can still be on the
    # mandible. Fade in the narrower neck outline with neighbourhood
    # support, letting the mesh regularizer bridge uncertain rows.
    neck_support = hinit._smoothstep(w_nk_sm[neck_mask], 0.5, 1.0)
    for it in range(n_it):
        arap_res = sil2d._arap_residual(x_rest, verts, edges, edge_w)
        v_n, fn = hinit.vertex_normals(verts, st)
        H, rhs, r_cache = np.zeros((n, 3, 3)), np.zeros((n, 3)), {}
        lam = stiff * (2.2 * ((0.55 / 2.2) ** (float(it) / float(max(1, n_it - 1)))))
        deadz, ramp = 0.08, 0.65

        for vid in views_used:
            r_ax, u_ax, d_ax = v_axes[vid]
            px, py = sil_lm._project_view_coords(verts, vid, center_h, half_ext_h, res_h)
            cur_m = r_cache[sdf_mod._OPP_MAP[vid]][:, ::-1] if sdf_mod._OPP_MAP.get(vid) in r_cache else sil_lm.rasterize_ortho_mask_fast(verts, st, vid, center_h, half_ext_h, res_h)
            r_cache[vid] = cur_m
            w_rim = np.clip((3.5 - sdf_mod._bilinear_sample(sdf_mod.chamfer_edge_dist(cur_m).astype(np.float64), px, py)) / 2.5, 0.0, 1.0)
            fdot = fn @ d_ax
            hp, hn = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool)
            if np.any(fdot > 0.0): hp[st[fdot > 0.0].ravel()] = True
            if np.any(fdot < 0.0): hn[st[fdot < 0.0].ravel()] = True
            nr, nu = v_n @ r_ax, v_n @ u_ax
            n2 = np.hypot(nr, nu)
            w_geo = np.where(hp & hn, 1.0, 0.35 * np.clip((n2 - 0.35) / 0.45, 0.0, 1.0))

            sdf_v, gx_v, gy_v, active = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n, dtype=bool)
            if vid in ("front", "back"):
                # CRANIUM + SUBMENTAL use head layer (submental one-sided outside-only so V-jaw stays razor-clean!)
                head_m = cran_mask | submental_mask
                for lkey, lmask in (("head_" + vid, head_m), ("neck_" + vid, neck_mask), ("full_" + vid, ear_mask)):
                    if lkey in layers and np.any(lmask):
                        g0, gx0, gy0 = layers[lkey]
                        sdf_v[lmask] = sdf_mod._bilinear_sample(g0, px[lmask], py[lmask])
                        gx_v[lmask] = sdf_mod._bilinear_sample(gx0, px[lmask], py[lmask])
                        gy_v[lmask] = sdf_mod._bilinear_sample(gy0, px[lmask], py[lmask])
                        active[lmask] = True
            elif ("side_" + vid) in layers:
                # Decoupled side layers: HEAD/SUBMENTAL -> side_left/right; NECK -> neck_side_left/right (NEVER pulls throat into chin!)
                g0, gx0, gy0 = layers["side_" + vid]
                hm_s = (~ear_mask) & (~neck_mask)
                sdf_v[hm_s] = sdf_mod._bilinear_sample(g0, px[hm_s], py[hm_s])
                gx_v[hm_s] = sdf_mod._bilinear_sample(gx0, px[hm_s], py[hm_s])
                gy_v[hm_s] = sdf_mod._bilinear_sample(gy0, px[hm_s], py[hm_s])
                active[hm_s] = True
                nsk = "neck_side_" + vid
                if nsk in layers and np.any(neck_mask):
                    gn, gxn, gyn = layers[nsk]
                    sdf_v[neck_mask] = sdf_mod._bilinear_sample(gn, px[neck_mask], py[neck_mask])
                    gx_v[neck_mask] = sdf_mod._bilinear_sample(gxn, px[neck_mask], py[neck_mask])
                    gy_v[neck_mask] = sdf_mod._bilinear_sample(gyn, px[neck_mask], py[neck_mask])
                    active[neck_mask] = True
                elif np.any(neck_mask):
                    sdf_v[neck_mask] = sdf_mod._bilinear_sample(g0, px[neck_mask], py[neck_mask])
                    gx_v[neck_mask] = sdf_mod._bilinear_sample(gx0, px[neck_mask], py[neck_mask])
                    gy_v[neck_mask] = sdf_mod._bilinear_sample(gy0, px[neck_mask], py[neck_mask])
                    active[neck_mask] = True

            align = (nr * gx_v + nu * gy_v) / np.maximum(n2, 1e-6)
            out_m = active & (sdf_v > deadz)
            in_m = active & (~out_m) & (sdf_v < -deadz) & (w_rim > 0.01) & (align > 0.10) & (w_geo > 0.01)
            wv = np.zeros(n)
            wv[out_m] = 1.45 * np.where(w_rim[out_m] > 0.05, 1.0, np.maximum(w_geo[out_m], 0.35)) * np.clip((sdf_v[out_m] - deadz) / ramp, 0.0, 1.0)
            wv[in_m] = 1.30 * w_rim[in_m] * w_geo[in_m] * np.clip((align[in_m] - 0.10) / 0.50, 0.0, 1.0) * np.clip((-sdf_v[in_m] - deadz) / ramp, 0.0, 1.0)
            if vid in ("front", "back") and np.any(submental_mask):
                wv[submental_mask & in_m] = 0.0
                wv[submental_mask & out_m] *= 0.95
            if vid in ("front", "back") and np.any(neck_mask):
                # Normal-gate front/back neck SDF strictly to lateral sides (|n_x| > 0.35) so front throat NEVER extrudes square corners!
                wv[neck_mask] *= hinit._smoothstep(np.abs(v_n[neck_mask, 0]), 0.25, 0.55)
            if vid in ("front", "back") and np.any(ear_mask):
                wv[ear_mask & out_m] *= 0.35
                wv[ear_mask & in_m] *= 0.25
            if vid in ("left", "right") and np.any(neck_mask):
                # Normal-gate side neck SDF strictly to front throat & back nape (|n_y| > 0.35), keeping elliptical cylinder round!
                wv[neck_mask & in_m] *= hinit._smoothstep(np.abs(v_n[neck_mask & in_m, 1]), 0.30, 0.60)
                wv[neck_mask & out_m] *= 2.2 * hinit._smoothstep(np.abs(v_n[neck_mask & out_m, 1]), 0.20, 0.50)
            if vid in ("left", "right") and np.any(submental_mask):
                wv[submental_mask & in_m] = 0.0
                wv[submental_mask & out_m] *= 2.0
            if np.any(nk_seam):
                wv[nk_seam] *= (0.30 if vid in ("front", "back") else 0.25)
                wv[neck_mask] *= neck_support
            wv[cav_mask] = 0.0
            # Give anterior midline side profile full SDF authority (don't damp nose/lips by 45% prot!)
            prot_damp = 1.0 - 0.45 * prot
            if vid in ("left", "right") and t_side is not None:
                mid_f = cran_mask & (~cav_mask) & (~ear_mask) & (np.abs(verts[:, 0] - x_piv) < 0.032) & (verts[:, 1] < float(t_side["y_cerv"]))
                prot_damp = np.where(mid_f, 1.0, prot_damp)
                wv[mid_f] *= 1.50
            wv *= prot_damp * (1.0 - lw)

            g3 = gx_v[:, None] * r_ax[None, :] + gy_v[:, None] * u_ax[None, :]
            disp = (np.clip(-sdf_v, -max_step_px, max_step_px) * w_px)[:, None] * g3
            wt = pair_w[vid] * wv
            H += wt[:, None, None] * (0.95 * (g3[:, :, None] * g3[:, None, :]) + 0.05 * v_planes[vid][None, :, :])
            rhs += wt[:, None] * disp

        # Smooth one-sided upward Z jaw-floor constraint (floor NEVER slopes downward below chin tip!)
        if jaw_floor is not None:
            y_jk, z_jk, z_mt, y_pt, z_ct, y_ct, x_mt, hw_jr, w_sub = jaw_floor
            lat_f = np.clip(np.abs(verts[:, 0] - x_mt) / max(hw_jr, 0.025), 0.0, 1.0)
            z_jy = np.interp(verts[:, 1], y_jk, z_jk)
            u_th = np.clip((verts[:, 1] - y_pt) / max(y_ct - y_pt, 0.015), 0.0, 1.0)
            z_base_fl = z_mt + max(0.0, z_ct - z_mt) * u_th
            lat_mix = (lat_f ** 1.35) * hinit._smoothstep(verts[:, 1], y_pt + 0.008, y_pt + 0.028)
            z_fl = z_base_fl + (z_jy - z_base_fl) * lat_mix
            sag = (w_sub > 0.05) & (~neck_mask) & (~ear_mask) & (verts[:, 1] <= y_jk[-1] + 0.015) & (verts[:, 2] < z_fl)
            if np.any(sag):
                si = np.flatnonzero(sag)
                w_jf = (1.15 * lam) * w_sub[si] * (1.0 - lw[si])
                H[si, 2, 2] += w_jf
                rhs[si, 2] += w_jf * (z_fl[si] - verts[si, 2])
        eyes.add_rim_terms(H, rhs, tracking, verts, x_rest, lam)
        if ear_groups:
            ear3d.add_ear_similarity_terms(H, rhs, verts, ear_groups, lam, lm_mod.umeyama_similarity, lm_mod.apply_similarity, strength=1.55, lock_w=lw, max_rot_deg=8.0)
        for vi, target, strength in pins:
            weight = strength * (1.0 - lw[vi])
            H[vi] += weight * np.eye(3)
            rhs[vi] += weight * (target - verts[vi])
        if np.any(lw > 1e-4):
            pw_c = 45.0 * lw
            H[:, 0, 0] += pw_c; H[:, 1, 1] += pw_c; H[:, 2, 2] += pw_c
            rhs += pw_c[:, None] * (sv - verts)

        v_cand = verts + 0.85 * sil2d._solve_block3_cg(n, edges, rhs + lam * arap_res, H, lam, edge_w, max_iter=48)
        if symmetry_x:
            v_cand = sil2d._apply_mirror_cache(v_cand, mirror_cache, x_piv, 1.0 if it == n_it - 1 else 0.60)
            v_cand = (1.0 - lw[:, None]) * v_cand + lw[:, None] * sv
        verts = sil2d._damp_bad_geom(verts, v_cand, st, edges, rest_elen)

    # Gentle zero-shrinkage Taubin polish ONLY along neck/submental seam (never touches ears/cavities/collar)
    seam_w = np.maximum(hinit._diffuse_mask(submental_mask, edges, n, steps=2), hinit._diffuse_mask(nk_seam, edges, n, steps=2)) * (1.0 - lw) * (~cav_mask) * (~ear_mask) * (prot < 0.2)
    if np.any(seam_w > 0.05):
        v_pol = hinit._laplacian_smooth_weighted(verts, edges, seam_w, steps=2, lam=0.28)
        if symmetry_x:
            v_pol = sil2d._apply_mirror_cache(v_pol, mirror_cache, x_piv, 1.0)
            v_pol = (1.0 - lw[:, None]) * v_pol + lw[:, None] * sv
        verts = sil2d._damp_bad_geom(verts, v_pol, st, edges, rest_elen)
    if collar_mask is not None and np.any(collar_mask):
        verts[collar_mask] = sv[collar_mask]

    mobility_lock = np.where(collar_mask, 1.0, lw) if collar_mask is not None else lw
    if len(pins):
        mobility_lock = mobility_lock.copy()
        mobility_lock[[vi for vi, _, _ in pins]] = 1.0
    verts = _seat_chin(verts, (cran_mask | submental_mask) & ~cav_mask, mobility_lock, t_side, x_piv)
    verts = _fair_cheeks(verts, edges, skin, cav_mask, mobility_lock, x_piv, t_side, s_side, t_front)
    verts = _contain_mouth(verts, st, edges, cav_mask, ear_mask, neck_mask, mobility_lock, t_side, x_piv)
    verts = xfer.repair_foldovers(svr, verts, st, edges, mobility_lock, keep_facing=True)
    if t_front is not None and t_side is not None:
        fixed = cav_mask | ear_mask | (prot >= 0.99)
        verts = surface.relax_surface(verts, svr, st, edges, fixed, mobility_lock, t_side,
                                      center_h, half_ext_h, res_h, mirror_cache, front=t_front)
    metrics = hmet.measure_head_2d_metrics(verts, st, roi_masks, center_h, half_ext_h, collar_ref=sv, collar_mask=collar_mask, v_ref_inv=svr, z_eval_min=z_eval_min)
    if t_front is not None: metrics["front_jaw_conf"] = t_front.get("front_jaw_conf", 0.0)
    if t_side is not None: metrics["side_jaw_conf"] = t_side.get("side_jaw_conf", 0.0)
    return verts, metrics
