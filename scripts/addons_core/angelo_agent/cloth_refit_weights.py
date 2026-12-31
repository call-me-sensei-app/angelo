# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Automatic garment weight repainting: anatomically guarded per-part transfer, vectorized smoothing & 4-bone cap.

Re-exports pure-NumPy helpers from ``cloth_refit_weight_math`` and reusable ``BodyWeightContext`` from
``cloth_weight_sampling``. Evaluates morphed body shape keys, preserves garment-only deform bones
(skirt/cape/ribbon chains), respects bound anatomical parts on sleeve rigid trim, and caches body
KDTrees/BVHs across multi-layer garment stacks.
"""

from .cloth_body_eval import find_body_armature, mesh_world_arrays_fast  # noqa: F401
from .cloth_geodesic_seeds import PART_TRUNK, is_single_tube_lower
from .cloth_geodesic_weights import (
    SPRING_HEM_GROUP,
    classify_garment_parts_geodesic,
    enforce_part_isolation_sparse,
    part_isolated_edges,
)
from .cloth_refit_align import detect_rigid_islands
from .cloth_refit_rigid import classify_garment_region
from .cloth_shoulder_weights import blend_armholes
from .cloth_refit_sim import compute_vertex_normals
from .cloth_refit_spec import MAX_BODY_SPARSE_K
from .cloth_refit_state import effective_garment_local_coords
from .cloth_refit_weight_math import (  # noqa: F401
    _knn_idw_weights_numpy,
    pack_sparse_row,
    prune_and_normalize_sparse,
    prune_and_normalize_weights,
    smooth_weights_sparse,
    smooth_weights_topology,
    transfer_weights_arrays,
    unify_rigid_island_weights,
    unify_rigid_islands_sparse,
)
from .cloth_weight_sampling import (  # noqa: F401
    BodyWeightContext,
    _UTILITY_GROUPS,
    add_sparse_vert as _add_sparse_vert,
    barycentric_on_tri as _barycentric_on_tri,
    bone_chain_sets as _bone_chain_sets,
    classify_body_verts as _classify_body_verts,
    extract_body_weights_sparse as _extract_body_weights_sparse,
    is_utility_group as _is_utility_group,
    map_rigid_island_parts,
)


def _ensure_armature_modifier(garment_obj, armature_obj, body_obj):
    """Ensure ``garment_obj`` has an ARMATURE modifier bound to ``armature_obj`` (above SUBSURF)."""
    if armature_obj is None:
        return False
    existing = next((m for m in garment_obj.modifiers if m.type == "ARMATURE"), None)
    if existing is not None:
        existing.object = armature_obj
        existing.use_vertex_groups = True
        return True
    mod = garment_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = armature_obj
    mod.use_vertex_groups = True
    # Equal weights deform differently at bends under linear vs dual quaternion
    # skinning. Match the body on first bind, leaving existing artist settings alone.
    for body_mod in body_obj.modifiers:
        if body_mod.type == "ARMATURE" and body_mod.object == armature_obj and body_mod.show_viewport:
            mod.use_deform_preserve_volume = body_mod.use_deform_preserve_volume
            break
    mods = list(garment_obj.modifiers)
    smooth_idx = next((i for i, m in enumerate(mods) if m.type in ("SUBSURF", "MULTIRES")), None)
    if smooth_idx is not None:
        cur_idx = mods.index(mod)
        if cur_idx > smooth_idx:
            garment_obj.modifiers.move(cur_idx, smooth_idx)
    return True


def _seam_transition_mask(g_idx, g_val, g_edges, cloth_mask, chains, rings=2):
    """Identify vertices mixing non-adjacent kinematic chains (armpit/crotch) + ``rings`` topological neighbors."""
    import numpy as np

    n = len(g_idx)
    seam = np.zeros(n, dtype=bool)
    if not chains or n == 0:
        return seam
    arm_limb, leg_l, leg_r, trunk = chains["arm_limb"], chains["leg_l"], chains["leg_r"], chains["trunk"]
    for vi in range(n):
        if cloth_mask is not None and not cloth_mask[vi]:
            continue
        has_arm = has_trunk = has_ll = has_lr = False
        for j in range(g_idx.shape[1]):
            c = int(g_idx[vi, j])
            if c < 0 or g_val[vi, j] < 0.04:
                continue
            if c in arm_limb:
                has_arm = True
            elif c in trunk:
                has_trunk = True
            elif c in leg_l:
                has_ll = True
            elif c in leg_r:
                has_lr = True
        if (has_arm and has_trunk) or (has_ll and has_lr) or (has_arm and (has_ll or has_lr)):
            seam[vi] = True
    if not np.any(seam) or len(g_edges) == 0:
        return seam
    e = np.asarray(g_edges, dtype=np.int32).reshape(-1, 2)
    if cloth_mask is not None:
        e = e[cloth_mask[e[:, 0]] & cloth_mask[e[:, 1]]]
    for _ in range(rings):
        nxt = seam.copy()
        s0, s1 = seam[e[:, 0]], seam[e[:, 1]]
        nxt[e[s0, 1]] = True
        nxt[e[s1, 0]] = True
        seam = nxt
    return seam & cloth_mask if cloth_mask is not None else seam


def _blend_skirt_weights(idx, val, canonical, cloth_mask, parts, edges, region, ctx):
    """Soften abrupt nearest-leg changes on loose fabric bridging both thighs.

    A fixed number of smoothing rings covers less space on a dense pleated skirt.
    Blend left and right over a physical width set by the panel's free
    depth beyond the body. Preserve each pair's combined weight, including its
    existing fade into the pelvis and knee, and leave tight areas alone.
    """
    import numpy as np

    frame = ctx.body_frame
    if frame is None:
        return
    rows = np.flatnonzero(cloth_mask & (parts == PART_TRUNK) & (canonical[:, 2] < frame.z_crotch))
    # Garment Studio repaints front/back panels before their side seams are
    # welded. Share the seeder's region decision for those disconnected panels.
    if not len(rows) or not is_single_tube_lower(canonical, edges, frame, cloth_mask, garment_region=region):
        return

    x, y, z = canonical[rows].T
    _, cy, rx, ry = frame.sample_slice(z)
    slack = np.clip(np.abs(y - cy) - ry, 0.0, rx)
    # A central vertex shares motion equally. Influence from the far leg
    # decays smoothly towards the sides, with zero change at body contact.
    # At longer drops the same rotation separates the legs farther. Narrow
    # the transition there to retain support over each moving leg.
    width = 2.0 * rx
    band = slack * width / np.maximum(width, frame.z_crotch - z)
    left_share = 0.5 + 0.5 * np.tanh((x - frame.center_x) / np.maximum(band, 1e-8))
    fade = np.clip(np.minimum(slack, frame.z_crotch - z) / np.maximum(ry, 1e-8), 0.0, 1.0)
    fade = fade * fade * (3.0 - 2.0 * fade)
    cols = {name: i for i, name in enumerate(ctx.bone_names)}
    for role in ("thigh", "shin"):
        left = cols.get(frame.bone_roles.get(role + "_l"))
        right = cols.get(frame.bone_roles.get(role + "_r"))
        if left is None or right is None or left == right:
            continue

        # Use a free sparse slot to add the opposite bone. Do not evict an
        # unrelated influence when a row is already at the working limit.
        slots, weights = idx[rows], val[rows]
        wl = np.sum(np.where(slots == left, weights, 0.0), axis=1)
        wr = np.sum(np.where(slots == right, weights, 0.0), axis=1)
        delta = ((wl + wr) * left_share - wl) * fade
        fits = ((wl > 0) & (wr > 0)) | np.any(slots < 0, axis=1)
        active = np.flatnonzero(fits & (np.abs(delta) > 1e-5))
        if not len(active):
            continue
        target = rows[active]
        used = slots[active]
        for col, values in ((left, wl + delta), (right, wr - delta)):
            # Sparse rows are packed with all unused slots at the end.
            pos = np.argmax((used == col) | (used < 0), axis=1)
            idx[target, pos] = col
            val[target, pos] = values[active]


def repaint_garment_weights(
    body_obj,
    garment_obj,
    armature_obj=None,
    *,
    smooth_iters=4,
    preserve_rigid_islands=True,
    max_influences=4,
    cloth_mask=None,
    rigid_islands=None,
    garment_world_co=None,
    pin_groups=(),
    weight_transfer_mode="GEODESIC",
    body_ctx=None,
    seam_pairs=None,
    inpaint_mode="POINT",
    anatomy_guard="AUTO",
    transfer_mask="",
    invert_transfer_mask=False,
    inpaint_mask="",
    invert_inpaint_mask=False,
    inpaint_threshold=0.5,
    max_distance=None,
    max_normal_angle=60.0,
    smooth_strength=None,
    prepared_source=None,
):
    """Transfer anatomically guarded, normal-compatible smoothed bone weights from ``body_obj`` onto ``garment_obj``."""
    import numpy as np

    wmode_u = str(weight_transfer_mode or "GEODESIC").upper()
    if wmode_u == "ROBUST_INPAINT":
        from .weight_inpaint_blender import run_weight_transfer_blender
        from .weight_inpaint_spec import normalize_transfer_options

        arm = armature_obj or find_body_armature(body_obj)
        eff_smooth = float(smooth_strength) if smooth_strength is not None else min(1.0, max(0.0, float(smooth_iters) / 10.0))
        opts = normalize_transfer_options(
            inpaint_mode=inpaint_mode,
            anatomy_guard=anatomy_guard,
            max_distance=max_distance,
            max_normal_angle=max_normal_angle,
            transfer_mask=transfer_mask,
            invert_transfer_mask=invert_transfer_mask,
            inpaint_mask=inpaint_mask,
            invert_inpaint_mask=invert_inpaint_mask,
            inpaint_threshold=inpaint_threshold,
            smooth_strength=eff_smooth,
            max_influences=max_influences,
            preserve_rigid_islands=preserve_rigid_islands,
            bind_armature="AUTO",
        )
        res = run_weight_transfer_blender(
            body_obj,
            [garment_obj],
            armature_obj=arm,
            options=opts,
            prepared_source=prepared_source,
            target_world_cos=[garment_world_co] if garment_world_co is not None else None,
            pin_groups=pin_groups,
            seam_pairs_map={garment_obj.name: seam_pairs} if seam_pairs is not None else None,
            cloth_mask_map={garment_obj.name: cloth_mask} if cloth_mask is not None else None,
            rigid_islands_map={garment_obj.name: rigid_islands} if rigid_islands is not None else None,
        )
        t_rec = res["targets"][0] if res.get("targets") else {}
        return {
            "bone_groups_written": int(t_rec.get("bone_groups_written", 0)),
            "vertices_weighted": int(t_rec.get("vertices_written", 0)),
            "rigid_islands_unified": int(t_rec.get("rigid_islands_unified", 0)),
            "max_influences_enforced": int(max_influences),
            "measured_max_influences": int(t_rec.get("measured_max_influences", 0)),
            "armature_bound": bool(t_rec.get("armature_bound", False)),
            "weight_transfer_mode": "ROBUST_INPAINT",
            "blocked_cross_edges": int(t_rec.get("blocked_cross_edges", 0)),
            "inpaint_mode": t_rec.get("inpaint_mode", opts.inpaint_mode),
            "inpaint_backend": t_rec.get("backend", "NUMPY"),
            "direct_samples": int(t_rec.get("direct_samples", 0)),
            "direct_ratio": float(t_rec.get("direct_ratio", 0.0)),
            "inpainted_verts": int(t_rec.get("inpainted_verts", 0)),
            "shell_hard_ties": int(t_rec.get("shell_hard_ties", 0)),
            "shell_soft_bridges": int(t_rec.get("shell_soft_bridges", 0)),
            "shell_lining_bridges": int(t_rec.get("shell_lining_bridges", 0)),
            "shell_detached_bridges": int(t_rec.get("shell_detached_bridges", 0)),
            "warnings": list(t_rec.get("warnings") or ()),
        }

    arm = armature_obj or find_body_armature(body_obj)
    k_work = max(MAX_BODY_SPARSE_K, int(max_influences) * 2) if int(max_influences) > 0 else MAX_BODY_SPARSE_K
    ctx = body_ctx if (body_ctx is not None and body_ctx.body_obj == body_obj and body_ctx.k_work >= k_work) else BodyWeightContext(body_obj, arm, k_work=k_work)
    bone_names = ctx.bone_names
    n_g = len(garment_obj.data.vertices)
    if not bone_names or n_g == 0 or len(ctx.b_world) == 0:
        bound = _ensure_armature_modifier(garment_obj, arm, body_obj)
        return {
            "bone_groups_written": 0, "vertices_weighted": 0,
            "rigid_islands_unified": 0, "max_influences_enforced": int(max_influences), "armature_bound": bound,
        }

    g_world_fast, g_edges, g_tris_arr = mesh_world_arrays_fast(garment_obj)
    if garment_world_co is not None and len(garment_world_co) == n_g:
        g_world = np.asarray(garment_world_co, dtype=np.float64)
    else:
        g_local = effective_garment_local_coords(garment_obj)
        gw_arr = np.array(garment_obj.matrix_world, dtype=np.float64)
        g_world = g_local @ gw_arr[:3, :3].T + gw_arr[:3, 3]
    g_norms = compute_vertex_normals(g_world, g_tris_arr)

    if cloth_mask is None or rigid_islands is None:
        if preserve_rigid_islands:
            cloth_mask, rigid_islands = detect_rigid_islands(g_world, g_edges)
        else:
            cloth_mask, rigid_islands = np.ones(n_g, dtype=bool), []

    body_frame, chains = ctx.body_frame, ctx.chains
    orient = getattr(body_frame, "orient", None)
    canonical = orient.to_canonical(g_world) if orient is not None and not orient.is_canonical else g_world
    c_idx = np.flatnonzero(cloth_mask)
    g_region = "TORSO_TOP"
    if len(c_idx) >= 4:
        e_loc = None
        if len(g_edges):
            in_c = cloth_mask[g_edges[:, 0]] & cloth_mask[g_edges[:, 1]]
            remap = np.full(n_g, -1, dtype=np.int32)
            remap[c_idx] = np.arange(len(c_idx), dtype=np.int32)
            e_loc = remap[g_edges[in_c]]
        g_region = classify_garment_region(canonical[c_idx], e_loc)["region"]

    is_lower = (g_region in ("SKIRT", "PANTS")) or (
        body_frame is not None and len(c_idx) > 0 and float(g_world[c_idx, 2].max()) < body_frame.z_chest - 0.02 * body_frame.height
    )
    is_sleeveless = (g_region in ("TORSO_TOP", "DRESS")) and (not is_lower)

    use_geodesic = (str(weight_transfer_mode or "GEODESIC").upper() == "GEODESIC")
    if use_geodesic and body_frame is not None:
        # Weight the sewn graph before the pattern panels are welded.
        # Otherwise coincident cap vertices bind to different chains.
        if seam_pairs is not None and len(seam_pairs) and not is_lower and not is_sleeveless:
            g_edges = np.vstack((g_edges, seam_pairs))
        g_part, _p_dists = classify_garment_parts_geodesic(
            g_world, g_edges, body_frame, cloth_mask=cloth_mask, garment_region=g_region, bones=ctx.bones_info,
        )
        smooth_edges, blocked_edges = part_isolated_edges(g_edges, g_part, g_verts=g_world, body_frame=body_frame)
    else:
        g_part = np.zeros(n_g, dtype=np.int8)
        smooth_edges, blocked_edges = g_edges, 0

    raw_idx = np.full((n_g, k_work), -1, dtype=np.int32)
    raw_val = np.zeros((n_g, k_work), dtype=np.float64)
    for i in range(n_g):
        acc = ctx.sample_point(
            g_world[i], g_norms[i], int(g_part[i]),
            use_geodesic=use_geodesic, is_lower=is_lower, is_sleeveless=is_sleeveless,
        )
        raw_idx[i], raw_val[i] = pack_sparse_row(acc, k_work)

    sm_idx, sm_val = smooth_weights_sparse(raw_idx, raw_val, smooth_edges, cloth_mask=cloth_mask, iterations=smooth_iters)
    if smooth_iters > 0 and chains:
        seam_m = _seam_transition_mask(sm_idx, sm_val, smooth_edges, cloth_mask, chains, rings=2)
        if np.any(seam_m):
            sm_idx, sm_val = smooth_weights_sparse(
                sm_idx, sm_val, smooth_edges, cloth_mask=cloth_mask, iterations=8, lam=0.50, active_mask=seam_m,
            )
    if use_geodesic and chains:
        sm_idx, sm_val = enforce_part_isolation_sparse(
            sm_idx, sm_val, g_world, g_part, chains, body_frame, is_lower=is_lower, is_sleeveless=is_sleeveless,
        )
        if is_lower or g_region in ("DRESS", "SLEEVED_DRESS"):
            _blend_skirt_weights(sm_idx, sm_val, canonical, cloth_mask, g_part, g_edges, g_region, ctx)
    if preserve_rigid_islands and rigid_islands:
        island_parts = map_rigid_island_parts(g_world, g_tris_arr, cloth_mask, g_part, rigid_islands)
        sm_idx, sm_val = unify_rigid_islands_sparse(
            sm_idx, sm_val, g_world, rigid_islands,
            sample_point_fn=lambda pt, pid=0: ctx.sample_point(
                pt, None, int(pid), use_geodesic=use_geodesic, is_lower=is_lower, is_sleeveless=is_sleeveless,
            ),
            island_parts=island_parts,
        )
    fin_idx, fin_val = prune_and_normalize_sparse(sm_idx, sm_val, max_influences=max_influences)

    if use_geodesic and chains and not is_lower and not is_sleeveless and smooth_iters > 0 and fin_idx.shape[1] >= 2:
        blend_armholes(fin_idx, fin_val, canonical, g_edges, cloth_mask, ctx, seam_pairs)

    # Clear ONLY unlocked non-pinned body groups, preserving locked & garment-only deform bones (Astra P0-08).
    all_v = list(range(n_g))
    locked_names = {vg.name for vg in garment_obj.vertex_groups if bool(getattr(vg, "lock_weight", False))}
    protected_names = set(pin_groups or ()) | locked_names
    clear_set = set(bone_names) - protected_names
    for vg in garment_obj.vertex_groups:
        if vg.name in clear_set and not _is_utility_group(vg.name):
            vg.remove(all_v)

    col_buckets = {}
    weighted_mask = np.zeros(n_g, dtype=bool)
    for vi in range(n_g):
        for j in range(fin_idx.shape[1]):
            col = int(fin_idx[vi, j])
            if col < 0:
                break
            if bone_names[col] in protected_names:
                continue
            wv = float(fin_val[vi, j])
            if wv <= 1e-5:
                continue
            weighted_mask[vi] = True
            col_buckets.setdefault(col, {}).setdefault(round(wv, 6), []).append(vi)

    groups_used = 0
    for col in sorted(col_buckets):
        vg = garment_obj.vertex_groups.get(bone_names[col]) or garment_obj.vertex_groups.new(name=bone_names[col])
        groups_used += 1
        for wv, vlist in col_buckets[col].items():
            vg.add(vlist, wv, "REPLACE")

    bound = _ensure_armature_modifier(garment_obj, arm, body_obj)
    return {
        "bone_groups_written": groups_used, "vertices_weighted": int(np.count_nonzero(weighted_mask)),
        "rigid_islands_unified": len(rigid_islands) if preserve_rigid_islands else 0,
        "max_influences_enforced": int(max_influences), "armature_bound": bound,
        "weight_transfer_mode": "GEODESIC" if use_geodesic else "SURFACE",
        "blocked_cross_edges": blocked_edges,
    }
