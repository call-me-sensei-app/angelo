# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Angelo v3.0.0 Game Developer Superpack: Cage PBR Baker, Auto-LOD/Impostor, Collision Hulls, UV Pro & Preflight (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

BAKE_MAP_KINDS = ("TANGENT_NORMAL", "WORLD_NORMAL", "BENT_NORMAL", "AO", "CURVATURE", "THICKNESS", "CAVITY", "MATERIAL_ID")
HULL_MODES = ("CONVEX_DECOMPOSITION", "FIT_BOX", "FIT_SPHERE", "FIT_CAPSULE", "AUTO_BEST")
HULL_NAMING = ("UNREAL_UCX", "UNITY_COLLIDER", "GODOT_COLONLY")
GAME_UV_OPS = ("LIGHTMAP_UV2", "EQUALIZE_TEXEL_DENSITY", "TRIM_SHEET_SNAP", "PACK_ORM_CHANNELS")
ORM_LAYOUTS = ("ORM", "RMA", "MRA")
PREFLIGHT_OPS = ("PREFLIGHT_AUDIT", "AUTO_FIX_AND_EXPORT", "RETARGET_SKELETON", "BAKE_PIVOT_PAINTER")
ENGINE_PROFILES = ("UE5_HUMANOID", "UNITY_HUMANOID", "GODOT_HUMANOID", "VRM_HUMANOID")

GAME_CAGE_BAKE_SCHEMA = obj({
    "high_poly_object": nullable(text(64)),
    "cage_offset_m": number(0.001, 2.0, 0.05),
    "resolution": integer(64, 2048, 256),
    "maps": array(enum(BAKE_MAP_KINDS, "TANGENT_NORMAL"), 1, 8, ["TANGENT_NORMAL", "AO", "CURVATURE", "THICKNESS"]),
    "ray_samples": integer(4, 64, 12),
    "check_hard_edge_seams": boolean(True),
    "output_dir": nullable(text(512)),
}, required=())

GAME_LOD_IMPOSTOR_SCHEMA = obj({
    "lod_ratios": array(number(0.02, 0.95), 1, 5, [0.5, 0.25, 0.12]),
    "protect_uv_seams": boolean(True),
    "protect_joints": boolean(True),
    "bake_octahedral_impostor": boolean(False),
    "impostor_grid": integer(2, 12, 6),
    "impostor_resolution": integer(64, 1024, 256),
    "output_dir": nullable(text(512)),
}, required=())

GAME_COLLISION_HULLS_SCHEMA = obj({
    "mode": enum(HULL_MODES, "CONVEX_DECOMPOSITION"),
    "max_hulls": integer(1, 32, 8),
    "concavity_threshold": number(0.01, 0.6, 0.08),
    "naming_convention": enum(HULL_NAMING, "UNREAL_UCX"),
    "clearance_check": boolean(True),
}, required=("mode",))

GAME_UV_KIT_SCHEMA = obj({
    "operation": enum(GAME_UV_OPS, "LIGHTMAP_UV2"),
    "target_texel_density_px_per_m": number(32.0, 8192.0, 512.0),
    "texture_resolution": integer(64, 4096, 1024),
    "lightmap_padding_px": integer(1, 32, 4),
    "trim_strips": integer(2, 16, 4),
    "trim_strip_index": integer(0, 15, 0),
    "orm_layout": enum(ORM_LAYOUTS, "ORM"),
    "ao_image": nullable(text(128)),
    "roughness_image": nullable(text(128)),
    "metallic_image": nullable(text(128)),
    "output_path": nullable(text(512)),
}, required=("operation",))

GAME_PREFLIGHT_SCHEMA = obj({
    "operation": enum(PREFLIGHT_OPS, "PREFLIGHT_AUDIT"),
    "target_profile": enum(ENGINE_PROFILES, "UE5_HUMANOID"),
    "target_objects": array(text(64), 0, 64, []),
    "armature": nullable(text(64)),
    "max_triangles": integer(100, 2000000, 65000),
    "max_bone_influences": integer(1, 8, 4),
    "output_dir": nullable(text(512)),
}, required=("operation",))

GAME_DEV_SCHEMAS = {
    "game_cage_bake": GAME_CAGE_BAKE_SCHEMA,
    "game_lod_impostor": GAME_LOD_IMPOSTOR_SCHEMA,
    "game_collision_hulls": GAME_COLLISION_HULLS_SCHEMA,
    "game_uv_kit": GAME_UV_KIT_SCHEMA,
    "game_preflight_export": GAME_PREFLIGHT_SCHEMA,
}
GAME_DEV_SCENE_KINDS = frozenset({"game_preflight_export"})
GAME_DEV_MUTATIONS = {
    "game_cage_bake": ("object", "mesh", "images"),
    "game_lod_impostor": ("object", "mesh", "images"),
    "game_collision_hulls": ("object", "mesh"),
    "game_uv_kit": ("object", "mesh", "images"),
    "game_preflight_export": ("object", "mesh", "armature", "images"),
}
GAME_DEV_GEOMETRY_KEEPS = frozenset(GAME_DEV_SCHEMAS.keys())
GAME_DEV_NOTES = {
    "game_cage_bake": (
        "game_cage_bake: inflated-cage BVH high-to-low PBR baker producing Tangent Normal, World Normal, "
        "Bent Normal, AO, Curvature, Thickness, Cavity & Material ID maps plus hard-edge UV-seam audit."
    ),
    "game_lod_impostor": (
        "game_lod_impostor: generates silhouette/UV/joint-preserving LOD1-LOD4 chains and optional "
        "Octahedral Impostor Atlases (Albedo, Normal, Depth) for distant game assets."
    ),
    "game_collision_hulls": (
        "game_collision_hulls: recursive concavity-guided convex hull decomposition and tight Box/Sphere/Capsule "
        "fitting with engine-ready UCX_/UBX_/USP_/UCP_ / Collider / -colonly naming and clearance audit."
    ),
    "game_uv_kit": (
        "game_uv_kit: non-overlapping pixel-padded Lightmap UV2 generator with overlap check, global Texel "
        "Density equalizer (px/m), Trim Sheet strip mapper, and ORM/RMA/MRA channel packer."
    ),
    "game_preflight_export": (
        "game_preflight_export: automated game-engine preflight budget & rigging gate (<=4 bone weights, "
        "transforms, UVs, scale, triangles), Humanoid skeleton retargeter, and Foliage Pivot Painter baker."
    ),
}


def game_dev_spec_rules():
    return {}


def game_dev_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    refs = []
    if kind == "game_cage_bake" and isinstance(p.get("high_poly_object"), str) and p["high_poly_object"].strip():
        refs.append(p["high_poly_object"])
    elif kind == "game_preflight_export":
        if isinstance(p.get("armature"), str) and p["armature"].strip():
            refs.append(p["armature"])
        refs.extend(h for h in p.get("target_objects", ()) if isinstance(h, str) and h.strip())
    return refs
