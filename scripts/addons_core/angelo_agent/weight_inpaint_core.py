# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified pure-NumPy Robust Skin Weight Transfer via Harmonic Weight Inpainting (zero ``bpy``).

Combines confidence-gated barycentric sampling, double-wall shell pairing (hard ties + soft
cross-shell bridges), 3-stage humanoid anatomical isolation, C++17 Eigen ``SimplicialLDLT``
harmonic inpainting (with exact NumPy PCG fallback), boundary-band soft-anchor smoothing,
and non-destructive Transfer Mask / locked-group / influence-cap finalization.
"""

import math

import numpy as np

from .cloth_geodesic_weights import (
    banned_bone_cols_for_part,
    enforce_part_isolation_dense,
    part_isolated_edges,
)
from .cloth_refit_align import detect_rigid_islands
from .cloth_refit_weight_math import unify_rigid_island_weights
from .weight_inpaint_finish import (
    apply_boundary_soft_anchors,
    closest_point_on_triangles_numpy,
    collapse_hard_ties,
    compute_barycentric_batch,
    finalize_masks_and_limits,
    merge_edges_sum,
)
from .weight_inpaint_bridges import build_cross_shell_bridges
from .weight_inpaint_shells import (
    compute_vertex_normals_and_areas,
    connected_components_from_edges,
    detect_double_walls_and_orientation,
)
from .weight_inpaint_solver import (
    CONSTRAINT_UNKNOWN,
    build_cotangent_graph,
    dense_anchors_to_csr,
    solve_harmonic_inpaint,
)
from .weight_inpaint_spec import (
    MAX_INPAINT_BONES,
    REJ_ANATOMY,
    REJ_DISTANCE,
    REJ_INPAINT_MASK,
    REJ_INNER_LINING,
    REJ_NO_HIT,
    REJ_NONE,
    REJ_NORMAL,
    REJ_SPIKE,
    REJ_ZERO_SOURCE_WEIGHT,
    SHELL_INNER_FOLLOWER,
    check_transfer_memory_budget,
    coerce_transfer_options,
)


def transfer_weights_inpaint_arrays(
    tgt_verts,
    tgt_tris,
    tgt_edges,
    src_verts,
    src_tris,
    src_weights,
    *,
    hit_tri_idx=None,
    hit_pts=None,
    hit_normals=None,
    options=None,
    tgt_parts=None,
    src_parts=None,
    chains=None,
    body_frame=None,
    is_lower=False,
    is_sleeveless=False,
    seam_pairs=None,
    old_editable_weights=None,
    protected_weight_sum=None,
    protected_slot_count=None,
    editable_col_mask=None,
    transfer_mask=None,
    inpaint_mask=None,
    cloth_mask=None,
    rigid_islands=None,
    return_diagnostics=False,
):
    """End-to-end pure-NumPy Robust Skin Weight Transfer via Harmonic Weight Inpainting."""
    opts = coerce_transfer_options(options)
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    tt = np.asarray(tgt_tris, dtype=np.int32).reshape(-1, 3) if (tgt_tris is not None and len(tgt_tris)) else np.zeros((0, 3), dtype=np.int32)
    te = np.asarray(tgt_edges, dtype=np.int32).reshape(-1, 2) if (tgt_edges is not None and len(tgt_edges)) else np.zeros((0, 2), dtype=np.int32)
    sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
    st = np.asarray(src_tris, dtype=np.int32).reshape(-1, 3) if (src_tris is not None and len(src_tris)) else np.zeros((0, 3), dtype=np.int32)
    sw = np.asarray(src_weights, dtype=np.float64)
    n_t = len(tv)
    if sw.ndim != 2 or len(sw) != len(sv):
        raise ValueError(f"src_weights must have shape ({len(sv)}, n_bones), got {tuple(sw.shape)}")
    n_b = int(sw.shape[1])
    if n_b > MAX_INPAINT_BONES:
        raise ValueError(f"Source bone count ({n_b}) exceeds safe inpainting limit ({MAX_INPAINT_BONES})")

    if n_t == 0 or len(sv) == 0 or n_b == 0:
        return np.zeros((n_t, n_b), dtype=np.float64), {"backend": "NONE", "direct_samples": 0, "inpainted_verts": 0}
    check_transfer_memory_budget(len(sv), n_t, n_b)
    if len(st) == 0:
        raise ValueError("Source mesh has no triangles for skin weight sampling")
    if int(st.min()) < 0 or int(st.max()) >= len(sv):
        raise ValueError("src_tris contains out-of-range vertex index")
    if len(tt) and (int(tt.min()) < 0 or int(tt.max()) >= n_t):
        raise ValueError("tgt_tris contains out-of-range vertex index")
    if len(te) and (int(te.min()) < 0 or int(te.max()) >= n_t):
        raise ValueError("tgt_edges contains out-of-range vertex index")
    if not np.all(np.isfinite(tv)) or not np.all(np.isfinite(sv)) or not np.all(np.isfinite(sw)):
        raise ValueError("Source or target mesh contains non-finite coordinates or weights")

    t_nrm, t_area = compute_vertex_normals_and_areas(tv, tt)
    has_parts = (
        tgt_parts is not None
        and src_parts is not None
        and len(tgt_parts) == n_t
        and len(src_parts) == len(sv)
    )
    use_anatomy = bool(opts.anatomy_guard != "OFF" and has_parts and (opts.anatomy_guard != "ON" or bool(chains)))
    if opts.anatomy_guard == "ON" and not use_anatomy:
        raise ValueError("anatomy_guard='ON' requires anatomical part classification and validated rig bone chains")
    tp = np.asarray(tgt_parts, dtype=np.int8) if use_anatomy else None
    sp = np.asarray(src_parts, dtype=np.int8) if use_anatomy else None

    if hit_tri_idx is None or hit_pts is None or hit_normals is None:
        if use_anatomy:
            hit_tri_idx = np.full(n_t, -1, dtype=np.int32)
            hit_pts = np.zeros((n_t, 3), dtype=np.float64)
            hit_normals = np.zeros((n_t, 3), dtype=np.float64)
            drop_arm = bool(is_lower or is_sleeveless)
            for pid in np.unique(tp):
                v_idx = np.flatnonzero(tp == pid)
                p_i = int(pid)
                ok_sv = (sp == p_i) | (sp == 0) | ((p_i == 0) and (not drop_arm))
                for a_p, b_p in ((1, 2), (3, 4), (1, 3), (1, 4), (2, 3), (2, 4)):
                    if p_i == a_p:
                        ok_sv &= (sp != b_p)
                    elif p_i == b_p:
                        ok_sv &= (sp != a_p)
                if drop_arm:
                    ok_sv &= (sp != 1) & (sp != 2)
                t_keep = np.flatnonzero(ok_sv[st[:, 0]] & ok_sv[st[:, 1]] & ok_sv[st[:, 2]])
                if len(t_keep) == 0:
                    t_keep = np.arange(len(st), dtype=np.int32)
                li, lp, ln = closest_point_on_triangles_numpy(tv[v_idx], sv, st[t_keep])
                hit_tri_idx[v_idx] = np.where(li >= 0, t_keep[np.maximum(li, 0)], -1)
                hit_pts[v_idx] = lp
                hit_normals[v_idx] = ln
        else:
            hit_tri_idx, hit_pts, hit_normals = closest_point_on_triangles_numpy(tv, sv, st)
    hi = np.asarray(hit_tri_idx, dtype=np.int32).reshape(n_t)
    hp = np.asarray(hit_pts, dtype=np.float64).reshape(n_t, 3)
    hn = np.asarray(hit_normals, dtype=np.float64).reshape(n_t, 3)
    valid_hit = (hi >= 0) & (hi < len(st))

    # 1. Double-wall shell pairing & logical orientation inference (never flips Blender faces).
    shell_info = detect_double_walls_and_orientation(
        tv, tt, te, t_nrm, t_area, hp, hn, valid_hit,
        part_tags=tp, detect_double_walls=(opts.inpaint_mode == "POINT"),
    )
    logical_n = shell_info["logical_normals"]
    shell_roles = shell_info["shell_roles"]
    hard_ties = shell_info["hard_ties"]
    lining_bridges = shell_info["lining_bridges"]

    # 2. Barycentric source sampling with optional per-corner anatomical filtering.
    safe_hi = np.where(valid_hit, hi, 0)
    v0_i, v1_i, v2_i = st[safe_hi, 0], st[safe_hi, 1], st[safe_hi, 2]
    bary = compute_barycentric_batch(hp, sv[v0_i], sv[v1_i], sv[v2_i])
    ok_anat = np.ones(n_t, dtype=bool)
    if use_anatomy:
        for ci, vi_arr in enumerate((v0_i, v1_i, v2_i)):
            p_s = sp[vi_arr]
            allow_torso_to_limb = (not is_lower) and (not is_sleeveless)
            compat = (tp == p_s) | (p_s == 0) | ((tp == 0) & allow_torso_to_limb)
            for a_p, b_p in ((1, 2), (3, 4), (1, 3), (1, 4), (2, 3), (2, 4)):
                compat &= ~(((tp == a_p) & (p_s == b_p)) | ((tp == b_p) & (p_s == a_p)))
            if is_lower or is_sleeveless:
                compat &= ~((p_s == 1) | (p_s == 2))
            bary[~compat, ci] = 0.0
        bs = np.sum(bary, axis=1)
        ok_anat = bs > 1e-6
        bary[ok_anat] /= bs[ok_anat, None]
        bary[~ok_anat] = 0.0

    raw_w = np.zeros((n_t, n_b), dtype=np.float64)
    for s0 in range(0, n_t, 4096):
        s1 = min(n_t, s0 + 4096)
        raw_w[s0:s1] = (
            bary[s0:s1, 0:1] * sw[v0_i[s0:s1]]
            + bary[s0:s1, 1:2] * sw[v1_i[s0:s1]]
            + bary[s0:s1, 2:3] * sw[v2_i[s0:s1]]
        )
    raw_w[~valid_hit] = 0.0
    if use_anatomy and chains:
        orient = getattr(body_frame, "orient", None) if body_frame is not None else None
        tv_c = orient.to_canonical(tv) if (orient is not None and not orient.is_canonical) else tv
        z_armpit = (float(body_frame.z_shoulder) - 0.12 * float(body_frame.height)) if body_frame is not None else -math.inf
        for vi in range(n_t):
            pid = int(tp[vi])
            if pid == 0 and (not is_lower) and (not is_sleeveless) and float(tv_c[vi, 2]) >= z_armpit:
                continue
            banned = banned_bone_cols_for_part(pid, chains, is_lower=is_lower, is_sleeveless=is_sleeveless)
            if banned:
                for col in banned:
                    if 0 <= col < n_b:
                        raw_w[vi, col] = 0.0
    raw_sum = np.sum(raw_w, axis=1)
    has_w = raw_sum > 1e-6
    raw_w[has_w] /= raw_sum[has_w, None]

    # 3. Confidence rejection bitflags.
    rej = np.zeros(n_t, dtype=np.int32)
    rej[~valid_hit] |= REJ_NO_HIT
    rej[shell_roles == SHELL_INNER_FOLLOWER] |= REJ_INNER_LINING
    rej[~ok_anat] |= REJ_ANATOMY
    rej[~has_w] |= REJ_ZERO_SOURCE_WEIGHT

    forced_mask = np.zeros(n_t, dtype=bool)
    if inpaint_mask is not None:
        im = np.asarray(inpaint_mask, dtype=np.float64).reshape(n_t)
        forced_mask = (im > 0.0) & (im >= float(opts.inpaint_threshold))
        rej[forced_mask] |= REJ_INPAINT_MASK

    cos_thresh = math.cos(math.radians(float(opts.max_normal_angle)))
    ndot = np.sum(logical_n * hn, axis=1)
    has_face_nrm = t_area > 1e-12
    rej[has_face_nrm & (ndot < cos_thresh)] |= REJ_NORMAL

    dists = np.linalg.norm(hp - tv, axis=1)
    diag = max(float(np.linalg.norm(tv.max(axis=0) - tv.min(axis=0))), 1e-6)
    med_edge = float(np.median(np.linalg.norm(tv[te[:, 1]] - tv[te[:, 0]], axis=1))) if len(te) else 0.01 * diag

    if opts.max_distance is not None:
        dist_thresh = float(opts.max_distance)
    else:
        prelim = (rej == REJ_NONE)
        if np.count_nonzero(prelim) >= 8:
            pd = dists[prelim]
            med_d = float(np.median(pd))
            mad_d = float(np.median(np.abs(pd - med_d)))
            d_floor = max(0.014 * diag, 2.2 * med_edge)
            d_cap = 0.085 * diag
            dist_thresh = min(d_cap, max(d_floor, med_d + 3.0 * 1.4826 * mad_d))
        else:
            dist_thresh = 0.06 * diag
    rej[dists > dist_thresh] |= REJ_DISTANCE
    confident = (rej == REJ_NONE)

    if len(te) and np.any(confident):
        both_c = confident[te[:, 0]] & confident[te[:, 1]]
        ec = te[both_c]
        if len(ec):
            l1 = np.empty(len(ec), dtype=np.float64)
            for s0 in range(0, len(ec), 2048):
                sl = ec[s0:s0 + 2048]
                l1[s0:s0 + len(sl)] = 0.5 * np.sum(np.abs(raw_w[sl[:, 0]] - raw_w[sl[:, 1]]), axis=1)
            agree_e = (l1 <= 0.78).astype(np.float64)
            agree = np.bincount(ec[:, 0], weights=agree_e, minlength=n_t) + np.bincount(ec[:, 1], weights=agree_e, minlength=n_t)
            tot = np.bincount(ec[:, 0], minlength=n_t).astype(np.float64) + np.bincount(ec[:, 1], minlength=n_t).astype(np.float64)
            med_c = float(np.median(dists[confident]))
            spike = confident & (tot >= 3.0) & ((agree / np.maximum(tot, 1.0)) < 0.20) & (dists > 1.15 * med_c)
            rej[spike] |= REJ_SPIKE
            confident &= ~spike

    # Centralized seed legality: respect forced-inpaint, inner-follower, anatomy, spike, normal & bounded distance.
    max_auto_recovery = max(0.25 * diag, 0.25)
    seed_legal = (
        valid_hit
        & has_w
        & ok_anat
        & (~forced_mask)
        & (shell_roles != SHELL_INNER_FOLLOWER)
        & ((rej & REJ_SPIKE) == 0)
        & ((~has_face_nrm) | (ndot >= cos_thresh))
        & (dists <= (dist_thresh if opts.max_distance is not None else max_auto_recovery))
    )
    promoted_anchors = 0
    if not np.any(confident):
        if np.all(forced_mask):
            raise ValueError("Inpaint mask covers all vertices leaving no confident anchors to inpaint from")
        if opts.max_distance is not None:
            raise ValueError(
                f"No target vertices passed confidence filters (max_distance={opts.max_distance:.4f} m, "
                f"max_normal_angle={opts.max_normal_angle:.1f} deg); widen distance/angle or check orientation"
            )
        if not np.any(seed_legal):
            raise ValueError(
                f"No legal confident source correspondences found within {max_auto_recovery:.2f} m "
                f"(max_normal_angle={opts.max_normal_angle:.1f} deg); check placement, angle, or masks"
            )
        ci = np.flatnonzero(seed_legal)
        best = ci[np.argsort(dists[ci])[:max(1, min(len(ci), max(4, n_t // 20)))]]
        confident[best] = True
        promoted_anchors += int(len(best))

    # 4. Canonical positive-conductance cotangent graph (+ wire edges) + anatomy isolation + cross-shell bridges.
    if len(tt):
        surf_e, surf_w, _mass = build_cotangent_graph(tv, tt, use_native=(opts.backend != "NUMPY"))
        if len(te):
            wire_floor = max(1e-6, 1e-3 * float(np.median(surf_w))) if len(surf_w) else 1e-4
            surf_e, surf_w = merge_edges_sum(n_t, [surf_e, te], [surf_w, np.full(len(te), wire_floor, dtype=np.float64)])
    else:
        surf_e, surf_w = te.copy(), np.ones(len(te), dtype=np.float64)
    if seam_pairs is not None and len(seam_pairs):
        sp_e = np.asarray(seam_pairs, dtype=np.int32).reshape(-1, 2)
        med_w = float(np.median(surf_w)) if len(surf_w) else 1.0
        surf_e, surf_w = merge_edges_sum(n_t, [surf_e, sp_e], [surf_w, np.full(len(sp_e), med_w, dtype=np.float64)])

    blocked_edges = 0
    if use_anatomy and len(surf_e):
        iso_e, blocked_edges = part_isolated_edges(surf_e, tp, g_verts=tv, body_frame=body_frame)
        if blocked_edges > 0:
            iso_keys = set(((np.minimum(iso_e[:, 0], iso_e[:, 1]).astype(np.int64) << 32) | np.maximum(iso_e[:, 0], iso_e[:, 1]).astype(np.int64)).tolist())
            s_keys = (np.minimum(surf_e[:, 0], surf_e[:, 1]).astype(np.int64) << 32) | np.maximum(surf_e[:, 0], surf_e[:, 1]).astype(np.int64)
            keep_m = np.array([int(k) in iso_keys for k in s_keys], dtype=bool)
            surf_e, surf_w = surf_e[keep_m], surf_w[keep_m]

    # Pre-filter hard ties against forced_mask BEFORE cross-shell bridging (P0-8/P0-14): demote rejected ties to soft lining bridges.
    eff_hard_ties = []
    eff_lining_bridges = list(lining_bridges)
    if opts.inpaint_mode == "POINT":
        for inn, out in hard_ties:
            if bool(forced_mask[int(inn)]) and not bool(forced_mask[int(out)]):
                eff_lining_bridges.append((int(inn), int(out), 1.0))
            else:
                eff_hard_ties.append((int(inn), int(out)))

    bridge_cnt, lining_bridge_cnt, detached_bridge_cnt = 0, 0, 0
    if opts.inpaint_mode == "POINT":
        b_e, b_w, bridge_cnt, lining_bridge_cnt, detached_bridge_cnt = build_cross_shell_bridges(
            tv, surf_e, surf_w, shell_roles=shell_roles, lining_bridges=eff_lining_bridges,
            confident_mask=confident, hard_ties=eff_hard_ties, part_tags=tp,
        )
        all_e, all_w = merge_edges_sum(n_t, [surf_e, b_e], [surf_w, b_w])
    else:
        all_e, all_w = surf_e, surf_w

    # 5. Collapse unambiguous 1-to-1 double-wall hard ties into shared DOFs (W_inner = W_outer).
    n_red, v_to_red, red_e, red_w, red_conf, red_raw_w, accepted_ties = collapse_hard_ties(
        n_t, eff_hard_ties if opts.inpaint_mode == "POINT" else (), all_e, all_w, confident, raw_w, forced_mask,
    )
    tie_cnt = len(accepted_ties)

    # 6. Resolve remaining unanchored connected components in O(N) using ONLY legal seeds (skip 100%-untouched mask comps).
    _cid, comps = connected_components_from_edges(n_red, red_e)
    comp_orig = [[] for _ in range(len(comps))]
    for vi in range(n_t):
        comp_orig[int(_cid[int(v_to_red[vi])])].append(vi)
    t_mask_arr = None if transfer_mask is None else np.asarray(transfer_mask, dtype=np.float64).reshape(n_t)
    unanchored_resolved = 0
    for cid_i, members in enumerate(comps):
        if np.any(red_conf[members]):
            continue
        orig_m = np.asarray(comp_orig[cid_i], dtype=np.int32)
        if len(orig_m) == 0:
            continue
        if t_mask_arr is not None and not np.any(t_mask_arr[orig_m] > 0.0):
            # Component is 100% masked out by Transfer Mask (untouched at finalization): anchor trivially for solver.
            rv0 = int(members[0])
            red_raw_w[rv0] = 0.0
            red_raw_w[rv0, 0] = 1.0
            red_conf[rv0] = True
            continue
        ok_m = orig_m[seed_legal[orig_m]]
        if len(ok_m) == 0:
            raise ValueError(
                f"Disconnected mesh component ({len(orig_m)} vertices) has no legal confident anchor; "
                f"use inpaint_mode='POINT' to bridge shells or widen filters/unmask an anchor"
            )
        best_v = int(ok_m[int(np.argmin(dists[ok_m]))])
        rv = int(v_to_red[best_v])
        red_raw_w[rv] = raw_w[best_v]
        red_conf[rv] = True
        unanchored_resolved += 1
        promoted_anchors += 1

    # 7. Soft-anchor boundary band + active bone compaction + exact harmonic solve.
    ck, cs = apply_boundary_soft_anchors(n_red, red_e, red_w, red_conf, opts.smooth_strength)
    anchored_rows = ck != CONSTRAINT_UNKNOWN
    active_bones = np.flatnonzero(np.any(red_raw_w[anchored_rows] > 1e-12, axis=0))
    if len(active_bones) == 0:
        raise ValueError("Anchored vertices contain zero active bone weights")
    so, sb, sw_csr = dense_anchors_to_csr(red_raw_w[:, active_bones], ck)

    solved_sub, solver_stats = solve_harmonic_inpaint(
        n_red, red_e, red_w, ck, cs, so, sb, sw_csr, len(active_bones), backend=opts.backend,
    )
    solved_red = np.zeros((n_red, n_b), dtype=np.float64)
    solved_red[:, active_bones] = solved_sub
    solved_full = solved_red[v_to_red]

    # 8. Stage 3 anatomical isolation + rigid-island unification + mask/lock/cap finalization.
    if use_anatomy and chains:
        solved_full = enforce_part_isolation_dense(
            solved_full, tv, tp, chains, body_frame, is_lower=is_lower, is_sleeveless=is_sleeveless,
        )
    rigid_cnt = 0
    if opts.preserve_rigid_islands:
        if cloth_mask is None or rigid_islands is None:
            _cm, rigid_islands = detect_rigid_islands(tv, te)
        safe_islands = [
            np.asarray(isl, dtype=np.int32).tolist()
            for isl in (rigid_islands or ())
            if len(isl) >= 3
            and not np.any(shell_roles[np.asarray(isl, dtype=np.int32)] == SHELL_INNER_FOLLOWER)
            and ((not use_anatomy) or len(np.unique(tp[np.asarray(isl, dtype=np.int32)])) == 1)
            and float(np.linalg.norm(tv[np.asarray(isl, dtype=np.int32)].max(axis=0) - tv[np.asarray(isl, dtype=np.int32)].min(axis=0))) <= 0.055 * diag
        ]
        if safe_islands:
            solved_full = unify_rigid_island_weights(solved_full, tv, safe_islands)
            rigid_cnt = len(safe_islands)

    final_w, mask_stats = finalize_masks_and_limits(
        solved_full,
        old_editable_w=old_editable_weights,
        protected_weight_sum=protected_weight_sum,
        protected_slot_count=protected_slot_count,
        editable_col_mask=editable_col_mask,
        transfer_mask=transfer_mask,
        max_influences=opts.max_influences,
        min_weight=opts.min_weight,
        hard_ties=accepted_ties if opts.inpaint_mode == "POINT" else (),
    )

    direct_cnt = int(np.count_nonzero(confident))
    direct_ratio = round(float(direct_cnt) / float(max(1, n_t)), 4)
    warnings_out = []
    if n_t >= 12 and direct_ratio < 0.25 and int(np.count_nonzero(shell_roles == SHELL_INNER_FOLLOWER)) < int(0.6 * n_t):
        warnings_out.append("low_direct_coverage")
    meta = {
        "backend": solver_stats.get("backend", "NUMPY"),
        "inpaint_mode": opts.inpaint_mode,
        "anatomy_guard_requested": opts.anatomy_guard,
        "anatomy_guard_active": bool(use_anatomy),
        "vertices_total": n_t,
        "direct_samples": direct_cnt,
        "direct_ratio": direct_ratio,
        "inpainted_verts": int(np.count_nonzero(~confident)),
        "promoted_anchors": int(promoted_anchors),
        "soft_anchors": int(solver_stats.get("soft_anchor_count", 0)),
        "shell_hard_ties": int(tie_cnt),
        "shell_soft_bridges": int(bridge_cnt),
        "shell_lining_bridges": int(lining_bridge_cnt),
        "shell_detached_bridges": int(detached_bridge_cnt),
        "inner_lining_verts": int(np.count_nonzero(shell_roles == SHELL_INNER_FOLLOWER)),
        "flipped_components": int(shell_info["flipped_components"]),
        "wall_thickness_mm": round(float(shell_info["wall_thickness_m"]) * 1000.0, 2),
        "inpaint_mask_forced": int(np.count_nonzero(forced_mask)),
        "effective_max_distance_m": round(float(dist_thresh), 6),
        "dist_thresh_mm": round(dist_thresh * 1000.0, 2),
        "blocked_cross_edges": int(blocked_edges),
        "unanchored_resolved": int(unanchored_resolved),
        "rigid_islands_unified": int(rigid_cnt),
        "active_bones": int(len(active_bones)),
        "max_influences_enforced": int(opts.max_influences),
        "maximum_residual": float(solver_stats.get("maximum_residual", 0.0)),
        "maximum_partition_error": float(solver_stats.get("maximum_partition_error", 0.0)),
        "factor_ms": float(solver_stats.get("factor_ms", 0.0)),
        "solve_ms": float(solver_stats.get("solve_ms", 0.0)),
        "warnings": warnings_out,
        "rejected_breakdown": {
            "no_hit": int(np.count_nonzero((rej & REJ_NO_HIT) != 0)),
            "zero_source_weight": int(np.count_nonzero((rej & REJ_ZERO_SOURCE_WEIGHT) != 0)),
            "distance": int(np.count_nonzero((rej & REJ_DISTANCE) != 0)),
            "normal": int(np.count_nonzero((rej & REJ_NORMAL) != 0)),
            "inner_lining": int(np.count_nonzero((rej & REJ_INNER_LINING) != 0)),
            "inpaint_mask": int(np.count_nonzero((rej & REJ_INPAINT_MASK) != 0)),
            "anatomy": int(np.count_nonzero((rej & REJ_ANATOMY) != 0)),
            "spike": int(np.count_nonzero((rej & REJ_SPIKE) != 0)),
        },
        **mask_stats,
    }
    if return_diagnostics:
        meta["_diag_inpainted_mask"] = (~confident).astype(np.float32)
    return final_w, meta
