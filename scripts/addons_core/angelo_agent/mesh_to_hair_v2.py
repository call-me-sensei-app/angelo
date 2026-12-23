# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Mesh-to-Hair v2 solver orchestrator (zero bpy dependency).

Combines Angelo's core Mesh-to-Hair pipeline with:
- 3-stage linear alpha-spill unmixing & 5-pass welded-graph geodesic chromaticity inpainting;
- Watertight scalp-dome closure & matrix-free PCG Dirichlet dermal skin reconstruction;
- 5-zone anatomical segmentation & FUE biometric facial hair (head_hair, mustache, beard, stubble, eyebrows);
- UE5 Groom v1.5 per-strand attribute generation (hair_region_id/groom_group_id, groom_guide,
  groom_root_uv, tapered per-point radius/width) while keeping scalp ``growth_zone_id`` untouched.
"""

import numpy as np

from .mesh_to_hair_dermis_math import reconstruct_watertight_dermis
from .mesh_to_hair_despill_math import run_three_stage_despill
from .mesh_to_hair_facial_math import (
    REGION_IDS,
    REGION_NAMES,
    classify_facial_hair_zones,
    estimate_head_frame,
    generate_facial_region_strands,
)
from .mesh_to_hair_field import (
    compute_hair_geodesic_field,
    extract_growth_zone,
    synthesize_cranial_cap,
)
from .mesh_to_hair_split import chroma_key_split_mesh, srgb_to_linear
from .mesh_to_hair_strands import resolve_bust_collisions, trace_mesh_guided_strands


def _compute_head_root_uvs(roots, frame):
    """Project head-hair roots into normalized ``[0, 1]^2`` cranial spherical UVs for ``groom_root_uv``."""
    if len(roots) == 0:
        return np.zeros((0, 2), dtype=np.float32)
    rel = np.asarray(roots, dtype=np.float64) - frame["origin"][None, :]
    x = rel @ frame["right"]
    y = rel @ frame["forward"]
    z = rel @ frame["up"]
    az = np.arctan2(x, -y)  # [-pi, pi]
    u = np.clip((az / (2.0 * np.pi)) + 0.5, 0.0, 1.0)
    r_xy = np.maximum(np.hypot(x, y), 1e-6)
    elev = np.arctan2(z, r_xy)  # [-pi/2, pi/2]
    v = np.clip((elev / np.pi) + 0.5, 0.0, 1.0)
    return np.column_stack([u, v]).astype(np.float32)


def _normalize_regions(enable_facial_hair, enabled_regions):
    """Resolve active semantic regions in canonical order."""
    if enabled_regions:
        out = []
        for r in enabled_regions:
            rn = str(r).strip().lower()
            if rn in REGION_IDS and rn not in out:
                out.append(rn)
        if out:
            return tuple(out)
    if enable_facial_hair:
        return REGION_NAMES
    return ("head_hair",)


def _select_guide_flags(n_strands, lock_ids=None, guide_fraction=0.20):
    """Mark ~20% of strands (at least 1 representative per macro-lock/region) as UE5 guides (1 vs 0)."""
    n = int(n_strands)
    if n <= 0:
        return np.zeros(0, dtype=np.int32)
    flags = np.zeros(n, dtype=np.int32)
    if n <= 4:
        flags[:] = 1
        return flags
    stride = max(2, int(round(1.0 / max(float(guide_fraction), 0.05))))
    if lock_ids is not None and len(lock_ids) == n:
        lids = np.asarray(lock_ids, dtype=np.int32)
        for lid in np.unique(lids).tolist():
            idxs = np.flatnonzero(lids == lid)
            flags[idxs[0]] = 1
            if len(idxs) > stride:
                flags[idxs[::stride]] = 1
    else:
        flags[::stride] = 1
    if not np.any(flags):
        flags[0] = 1
    return flags


def solve_mesh_to_hair_v2(
    source_verts, source_tris, source_tri_rgb=None, *,
    source_colors_srgb=False,
    source_tri_rgb_lookahead=None,
    scalp_verts=None, scalp_tris=None,
    collision_verts=None, collision_tris=None,
    chroma_key_mode="AUTO", chroma_key_color=(0.22, 0.92, 0.22),
    chroma_key_threshold=0.36, strand_count=384, segments_per_strand=12,
    macro_lock_count=28, clump_strength=0.55, curl_amplitude=0.008,
    curl_frequency=2.5, frizz_strength=0.005, strand_radius=0.0018,
    collision_margin=0.004, sample_albedo=True, despill_strength=0.85,
    base_color=(0.18, 0.11, 0.07), seed=19,
    enable_facial_hair=False, enabled_regions=None, facing_axis="AUTO",
    reconstruct_dermis=False, despill_v2=True,
):
    """Run the upgraded pure-NumPy Mesh-to-Hair v2 pipeline (head hair + optional facial zones + dermis)."""
    active_regions = _normalize_regions(enable_facial_hair, enabled_regions)
    # Key strictly on RAW source_tri_rgb so UV lookahead never misclassifies mannequin green faces as hair!
    hair_v, hair_t, hair_rgb, mann_v, mann_t, key_info, keyed_mask = chroma_key_split_mesh(
        source_verts, source_tris, source_tri_rgb,
        mode=chroma_key_mode, key_rgb=chroma_key_color, threshold=chroma_key_threshold,
        return_mask=True,
    )
    hair_mask = ~keyed_mask
    hair_rgb_for_color = hair_rgb
    hair_color_is_srgb = bool(source_colors_srgb)
    if (source_tri_rgb_lookahead is not None and len(source_tri_rgb_lookahead) == len(source_tris)
            and len(hair_t) == int(np.count_nonzero(hair_mask))):
        hair_rgb_for_color = np.asarray(source_tri_rgb_lookahead, dtype=np.float64)[hair_mask]
        hair_color_is_srgb = False  # Lookahead samples are already linear RGB!

    # Stage 2/3 linear alpha-spill unmixing + geodesic chromaticity inpainting on isolated hair triangles.
    despill_info = {"v2_applied": False, "residual_contaminated_frac": 0.0}
    eff_hair_rgb = hair_rgb_for_color
    colors_already_linear = not hair_color_is_srgb
    if despill_v2 and sample_albedo and hair_rgb_for_color is not None and len(hair_rgb_for_color) > 0:
        eff_hair_rgb, d_stats = run_three_stage_despill(
            hair_v, hair_t, hair_rgb_for_color,
            all_tri_rgb=source_tri_rgb,
            keyed_mask=keyed_mask if key_info.get("keyed") else None,
            key_rgb=chroma_key_color,
            strength=float(despill_strength),
            is_srgb=hair_color_is_srgb,
            all_tri_is_srgb=bool(source_colors_srgb),
            key_is_srgb=True,
            passes=5,
        )
        despill_info = {"v2_applied": True, **d_stats}
        colors_already_linear = True
    elif sample_albedo and hair_rgb_for_color is not None and hair_color_is_srgb:
        eff_hair_rgb = srgb_to_linear(hair_rgb_for_color)
        colors_already_linear = True

    # Resolve scalp surface + optional watertight dome closure / PCG Dirichlet dermis reconstruction.
    if scalp_verts is not None and scalp_tris is not None and len(scalp_tris) > 0:
        sv, st = np.asarray(scalp_verts, dtype=np.float64), np.asarray(scalp_tris, dtype=np.int32)
        scalp_source = "explicit_scalp"
    elif len(mann_t) > 0:
        sv, st = mann_v, mann_t
        scalp_source = "chroma_key_mannequin"
    else:
        sv, st = synthesize_cranial_cap(hair_v, hair_t)
        scalp_source = "synthesized_cranium"

    dermis_info = {"reconstructed": False, "closed_loops": 0, "remaining_boundary_loops": 0}
    reconstructed_v, reconstructed_t = sv, st
    if reconstruct_dermis and len(st) > 0:
        reconstructed_v, reconstructed_t, d_meta = reconstruct_watertight_dermis(sv, st)
        dermis_info = {"reconstructed": True, **d_meta}
        sv, st = reconstructed_v, reconstructed_t
        scalp_source = f"{scalp_source}_reconstructed"

    col_v = sv if (collision_verts is None or len(collision_verts) == 0) else np.asarray(collision_verts, dtype=np.float64)
    col_t = st if (collision_tris is None or len(collision_tris) == 0) else np.asarray(collision_tris, dtype=np.int32)

    frame = estimate_head_frame(sv, st, facing_axis=facing_axis)

    # 1. Head hair region (preserves growth_zone_id 0..4 untouched).
    parts_strands = []
    parts_locks = []
    parts_zones = []
    parts_regions = []
    parts_colors = []
    parts_radii = []
    parts_ruvs = []
    parts_guides = []
    region_counts = {rn: 0 for rn in REGION_NAMES}

    gz_tris = 0
    gz_area = 0.0
    gz_mask = np.zeros(len(st), dtype=bool)
    parting_x = float(frame["origin"][0])
    root_seed_verts = 0
    unique_locks = 0
    collision_pushes = 0
    base_col_arr = np.clip(np.asarray(base_color[:3], dtype=np.float64), 0.0, 1.0)
    mean_hair_col = base_col_arr.copy()

    if "head_hair" in active_regions and len(hair_t) > 0:
        gz = extract_growth_zone(sv, st, hair_v, hair_t, strand_count=strand_count, seed=seed)
        geo, flow, reach, seed_mask = compute_hair_geodesic_field(
            hair_v, hair_t, gz["growth_tri_centroids"], gz["head_width"],
            gz["cranial_z_min"], cranial_center=gz["cranial_center"], parting_x=gz["parting_x"],
        )
        traced = trace_mesh_guided_strands(
            hair_v, hair_t, gz, geo, flow, reach,
            hair_tri_rgb=eff_hair_rgb, segments_per_strand=segments_per_strand,
            macro_lock_count=macro_lock_count, clump_strength=clump_strength,
            curl_amplitude=curl_amplitude, curl_frequency=curl_frequency,
            frizz_strength=frizz_strength, collision_verts=col_v, collision_tris=col_t,
            collision_margin=collision_margin, sample_albedo=sample_albedo,
            despill_strength=0.0 if despill_info["v2_applied"] else float(despill_strength),
            key_rgb=chroma_key_color, base_color=base_color, seed=seed,
        )
        hs = traced["strands"]
        nh = len(hs)
        if nh > 0:
            parts_strands.append(hs)
            parts_locks.append(traced["macro_lock_ids"].astype(np.int32))
            parts_zones.append(traced["zone_ids"].astype(np.int32))
            parts_regions.append(np.full(nh, REGION_IDS["head_hair"], dtype=np.int32))
            parts_colors.append(traced["strand_colors"].astype(np.float64))
            parts_radii.append(np.full(nh, float(strand_radius), dtype=np.float64))
            parts_ruvs.append(_compute_head_root_uvs(hs[:, 0, :], frame))
            parts_guides.append(_select_guide_flags(nh, traced["macro_lock_ids"], guide_fraction=0.20))
            region_counts["head_hair"] = nh
            mean_hair_col = np.median(traced["strand_colors"], axis=0)
        gz_tris = int(np.count_nonzero(gz["growth_tri_mask"]))
        gz_area = float(gz["growth_zone_area"])
        gz_mask = gz["growth_tri_mask"]
        parting_x = float(gz["parting_x"])
        root_seed_verts = int(np.count_nonzero(seed_mask))
        unique_locks = int(traced["unique_locks"])
        collision_pushes += int(traced["collision_pushes"])

    # 2. Optional 4 facial hair regions (mustache=1, beard=2, stubble=3, eyebrows=4).
    facial_regions = [r for r in active_regions if r != "head_hair"]
    facial_zone_tris = {}
    if facial_regions and len(st) > 0:
        fzones = classify_facial_hair_zones(sv, st, hair_v, hair_t, frame, enabled_regions=active_regions)
        facial_zone_tris = {rn: int(np.count_nonzero(fzones["region_ids"] == REGION_IDS[rn])) for rn in facial_regions}
        # Budget per facial region proportional to strand_count.
        budget_scale = {
            "mustache": max(24, int(strand_count * 0.28)),
            "beard": max(40, int(strand_count * 0.55)),
            "stubble": max(48, int(strand_count * 0.65)),
            "eyebrows": max(24, int(strand_count * 0.24)),
        }
        lock_offset = max(unique_locks, 1)
        for rn in facial_regions:
            fres = generate_facial_region_strands(
                sv, st, fzones, frame,
                region_name=rn,
                strand_count=budget_scale[rn],
                segments=int(segments_per_strand),
                hair_verts=hair_v if len(hair_v) > 0 else None,
                base_color=mean_hair_col,
                seed=seed,
            )
            fs = fres["strands"]
            nf = len(fs)
            if nf == 0:
                continue
            if len(col_t) > 0 and rn in ("mustache", "beard"):
                fs, fp = resolve_bust_collisions(
                    fs, col_v, col_t, collision_margin=min(float(collision_margin), 0.0015),
                    cranial_center=frame["origin"], passes=1,
                )
                collision_pushes += int(fp)
            parts_strands.append(fs)
            parts_locks.append(np.full(nf, lock_offset + REGION_IDS[rn], dtype=np.int32))
            parts_zones.append(np.zeros(nf, dtype=np.int32))
            parts_regions.append(fres["region_ids"].astype(np.int32))
            parts_colors.append(fres["strand_colors"].astype(np.float64))
            parts_radii.append(fres["strand_radii"].astype(np.float64))
            parts_ruvs.append(fres["root_uvs"].astype(np.float32))
            parts_guides.append(_select_guide_flags(nf, None, guide_fraction=0.20))
            region_counts[rn] = nf

    if not parts_strands:
        raise ValueError("mesh_to_hair_groom: no strands generated for the requested regions")

    all_strands = np.concatenate(parts_strands, axis=0)
    all_locks = np.concatenate(parts_locks, axis=0)
    all_zones = np.concatenate(parts_zones, axis=0)
    all_regions = np.concatenate(parts_regions, axis=0)
    all_colors = np.concatenate(parts_colors, axis=0)
    all_radii = np.concatenate(parts_radii, axis=0)
    all_ruvs = np.concatenate(parts_ruvs, axis=0)
    all_guides = np.concatenate(parts_guides, axis=0)
    seg_lens = np.linalg.norm(all_strands[:, 1:, :] - all_strands[:, :-1, :], axis=2)
    strand_lengths = np.sum(seg_lens, axis=1)

    return {
        "strands": all_strands,
        "macro_lock_ids": all_locks,
        "zone_ids": all_zones,
        "hair_region_ids": all_regions,
        "groom_guide": all_guides,
        "groom_root_uv": all_ruvs,
        "strand_radii": all_radii,
        "strand_colors": all_colors,
        "strand_lengths": strand_lengths,
        "unique_locks": int(len(np.unique(all_locks))),
        "collision_pushes": int(collision_pushes),
        "key_info": key_info,
        "scalp_source": scalp_source,
        "hair_verts": hair_v,
        "hair_tris": hair_t,
        "hair_tri_rgb": eff_hair_rgb,
        "mannequin_verts": mann_v,
        "mannequin_tris": mann_t,
        "reconstructed_scalp_verts": reconstructed_v if reconstruct_dermis else np.zeros((0, 3), dtype=np.float64),
        "reconstructed_scalp_tris": reconstructed_t if reconstruct_dermis else np.zeros((0, 3), dtype=np.int32),
        "growth_zone_tris": gz_tris,
        "growth_zone_area": gz_area,
        "growth_zone_mask": gz_mask,
        "cranial_center": frame["origin"],
        "head_width": float(frame["head_w"]),
        "parting_x": parting_x,
        "root_seed_verts": root_seed_verts,
        "mean_strand_length": float(np.mean(strand_lengths)) if len(strand_lengths) else 0.0,
        "max_strand_length": float(np.max(strand_lengths)) if len(strand_lengths) else 0.0,
        "colors_already_linear": colors_already_linear,
        "region_counts": region_counts,
        "facial_zone_tris": facial_zone_tris,
        "dermis_info": dermis_info,
        "despill_info": despill_info,
    }
