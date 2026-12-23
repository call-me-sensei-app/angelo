# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Mesh-to-Hair geometry solver (zero bpy dependency).

Converts any sculpted or AI-generated hair mesh (including fused chroma-key
mannequin GLBs such as Tripo green-bust hairstyles) into production guide
strands, macro-locks, scalp growth zones, bust-collision-resolved splines,
and optional UV-mapped hair-card ribbons.
"""

import numpy as np

from .mesh_to_hair_field import (  # noqa: F401
    _estimate_cranial_frame,
    _ray_hits_hair_shell,
    _tri_geometry,
    cluster_macro_locks,
    compute_hair_geodesic_field,
    extract_growth_zone,
    synthesize_cranial_cap,
)
from .mesh_to_hair_split import (  # noqa: F401
    SpatialGrid3D,
    _compact_submesh,
    _triangle_adjacency,
    chroma_key_split_mesh,
    despill_rgb,
    rgb_to_hsv_array,
    srgb_to_linear,
    weld_coincident_vertices,
)
from .mesh_to_hair_strands import (  # noqa: F401
    _compute_vertex_normals,
    _resample_polyline,
    _smooth_strands_interior,
    build_hair_cards_geometry,
    resolve_bust_collisions,
    trace_mesh_guided_strands,
)
from .mesh_to_hair_v2 import solve_mesh_to_hair_v2  # noqa: F401


# ---------------------------------------------------------------------------
# End-to-End Pure-NumPy Pipeline Entry Point
# ---------------------------------------------------------------------------

def solve_mesh_to_hair(source_verts, source_tris, source_tri_rgb=None,
                       scalp_verts=None, scalp_tris=None,
                       collision_verts=None, collision_tris=None,
                       chroma_key_mode="AUTO", chroma_key_color=(0.22, 0.92, 0.22),
                       chroma_key_threshold=0.36, strand_count=384, segments_per_strand=12,
                       macro_lock_count=28, clump_strength=0.55, curl_amplitude=0.008,
                       curl_frequency=2.5, frizz_strength=0.005, collision_margin=0.004,
                       sample_albedo=True, despill_strength=0.85,
                       base_color=(0.18, 0.11, 0.07), seed=19):
    """Run the complete pure-NumPy Mesh-to-Hair conversion pipeline."""
    hair_v, hair_t, hair_rgb, mann_v, mann_t, key_info = chroma_key_split_mesh(
        source_verts, source_tris, source_tri_rgb,
        mode=chroma_key_mode, key_rgb=chroma_key_color, threshold=chroma_key_threshold,
    )

    if scalp_verts is not None and scalp_tris is not None and len(scalp_tris) > 0:
        sv, st = np.asarray(scalp_verts, dtype=np.float64), np.asarray(scalp_tris, dtype=np.int32)
        scalp_source = "explicit_scalp"
    elif len(mann_t) > 0:
        sv, st = mann_v, mann_t
        scalp_source = "chroma_key_mannequin"
    else:
        sv, st = synthesize_cranial_cap(hair_v, hair_t)
        scalp_source = "synthesized_cranium"

    col_v = sv if (collision_verts is None or len(collision_verts) == 0) else collision_verts
    col_t = st if (collision_tris is None or len(collision_tris) == 0) else collision_tris

    gz = extract_growth_zone(sv, st, hair_v, hair_t, strand_count=strand_count, seed=seed)
    geo, flow, reach, seed_mask = compute_hair_geodesic_field(
        hair_v, hair_t, gz["growth_tri_centroids"], gz["head_width"],
        gz["cranial_z_min"], cranial_center=gz["cranial_center"], parting_x=gz["parting_x"],
    )
    traced = trace_mesh_guided_strands(
        hair_v, hair_t, gz, geo, flow, reach,
        hair_tri_rgb=hair_rgb, segments_per_strand=segments_per_strand,
        macro_lock_count=macro_lock_count, clump_strength=clump_strength,
        curl_amplitude=curl_amplitude, curl_frequency=curl_frequency,
        frizz_strength=frizz_strength, collision_verts=col_v, collision_tris=col_t,
        collision_margin=collision_margin, sample_albedo=sample_albedo,
        despill_strength=despill_strength, key_rgb=chroma_key_color,
        base_color=base_color, seed=seed,
    )

    return {
        **traced,
        "key_info": key_info,
        "scalp_source": scalp_source,
        "hair_verts": hair_v,
        "hair_tris": hair_t,
        "hair_tri_rgb": hair_rgb,
        "mannequin_verts": mann_v,
        "mannequin_tris": mann_t,
        "growth_zone_tris": int(np.count_nonzero(gz["growth_tri_mask"])),
        "growth_zone_area": float(gz["growth_zone_area"]),
        "growth_zone_mask": gz["growth_tri_mask"],
        "cranial_center": gz["cranial_center"],
        "head_width": float(gz["head_width"]),
        "parting_x": float(gz["parting_x"]),
        "root_seed_verts": int(np.count_nonzero(seed_mask)),
        "mean_strand_length": float(np.mean(traced["strand_lengths"])) if len(traced["strand_lengths"]) else 0.0,
        "max_strand_length": float(np.max(traced["strand_lengths"])) if len(traced["strand_lengths"]) else 0.0,
    }
