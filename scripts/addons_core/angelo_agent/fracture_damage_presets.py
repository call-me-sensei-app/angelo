# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python constants, presets, socket specs, and schemas for Fracture & Edge Damage.

Strictly Blender-free (NO_NUMPY_OK) and kept under 500 lines.
"""

from .action_schema_types import boolean, enum, integer, nullable, number, obj, text, vector

ASSET_REL_PATH = "assets/fracture_edge_damage.blend"
ASSET_SHA256 = "f69ac3de012167765c4226928f403a58edb933dfda2d5ce09e306f877f0d4f09"
# Name-independent Merkle SHA-256 over root + 22 .Angelo_FED_* helper node groups.
BUNDLE_MERKLE_SHA256 = "d707c7d4dd7d87b02efcca3339b8943fd32cdfdbe5a88ea5460940817eaeab03"

TOP_NODE_GROUP_NAME = "Angelo Fracture & Edge Damage"
NODE_GROUP_NAME = TOP_NODE_GROUP_NAME
MODIFIER_NAME = "Angelo Fracture & Edge Damage"
SOLIDIFY_MODIFIER_NAME = "Angelo_Fracture_Solidify"
WEIGHTED_NORMAL_MODIFIER_NAME = "Angelo_Fracture_WeightedNormal"
HELPER_PREFIX = ".Angelo_FED_"
TAG_KEY = "angelo_fracture_damage_v1"
MAT_TAG_KEY = "angelo_fracture_mat_v1"
MAT_ROLE_KEY = "angelo_fracture_mat_role"
OWNED_SLOTS_KEY = "angelo_fracture_owned_slots"
LAST_ISLANDS_KEY = "angelo_fracture_last_islands"

METHOD_MENU_INDEX = {"MANUAL": 0, "AUTO": 1}
INDEX_TO_METHOD = {0: "MANUAL", 1: "AUTO"}

# (param_key, socket_id, value_kind) — all 46 non-geometry modifier inputs (exact match to .blend).
SOCKET_SPECS = (
    ("enable_fracture", "Socket_53", "bool"),
    ("method", "Socket_49", "menu"),
    ("iterations", "Socket_2", "int"),
    ("cut_position", "Socket_48", "vec3"),
    ("cut_rotation_deg", "Socket_46", "euler_deg"),
    ("resolution", "Socket_5", "int"),
    ("noise_scale", "Socket_69", "float"),
    ("noise_strength", "Socket_6", "float"),
    ("random_offset", "Socket_4", "float"),
    ("random_rotation", "Socket_11", "float"),
    ("hairline_strength", "Socket_42", "float"),
    ("interior_material_slot", "Socket_8", "int"),
    ("shade_smooth", "Socket_10", "bool"),
    ("harden_boundary", "Socket_58", "bool"),
    ("seed", "Socket_3", "int"),
    ("interior_detail", "Socket_31", "bool"),
    ("detail_noise_scale", "Socket_34", "float"),
    ("detail_noise_strength", "Socket_33", "float"),
    ("edge_mask_min", "Socket_35", "float"),
    ("edge_mask_max", "Socket_36", "float"),
    ("edge_damage", "Socket_20", "bool"),
    ("voxel_size", "Socket_66", "float"),
    ("edge_subdivisions", "Socket_67", "int"),
    ("surface_detail_ratio", "Socket_68", "int"),
    ("damage_depth", "Socket_22", "float"),
    ("edge_noise_scale", "Socket_52", "float"),
    ("edge_noise_strength", "Socket_61", "float"),
    ("micro_noise_scale", "Socket_62", "float"),
    ("micro_noise_strength", "Socket_63", "float"),
    ("macro_noise_scale", "Socket_64", "float"),
    ("macro_noise_strength", "Socket_65", "float"),
    ("avoid_interior", "Socket_70", "bool"),
    ("edge_damage_material_slot", "Socket_60", "int"),
    ("edge_shade_smooth", "Socket_56", "bool"),
    ("edge_harden_boundary", "Socket_57", "bool"),
    ("edge_seed", "Socket_23", "int"),
    ("mask_min_x", "Socket_24", "bool"),
    ("mask_max_x", "Socket_27", "bool"),
    ("mask_min_y", "Socket_25", "bool"),
    ("mask_max_y", "Socket_28", "bool"),
    ("mask_min_z", "Socket_26", "bool"),
    ("mask_max_z", "Socket_29", "bool"),
    ("mask_distance", "Socket_55", "float"),
    ("debug_explode", "Socket_39", "bool"),
    ("debug_delete_height", "Socket_40", "float"),
    ("debug_split_geometry", "Socket_9", "float"),
)

PARAM_TO_SOCKET = {k: (sid, kind) for k, sid, kind in SOCKET_SPECS}
SOCKET_TO_PARAM = {sid: (k, kind) for k, sid, kind in SOCKET_SPECS}
ALL_SOCKET_IDS = tuple(sid for _, sid, _ in SOCKET_SPECS)

DEFAULT_PARAMS = {
    "enable_fracture": True,
    "method": "AUTO",
    "cut_position": [0.0, 0.0, 0.0],
    "cut_rotation_deg": [0.0, 0.0, 0.0],
    "iterations": 4,
    "resolution": 24,
    "random_offset": 0.2,
    "random_rotation": 0.2,
    "noise_scale": 0.3,
    "noise_strength": 0.4,
    "hairline_strength": 0.005,
    "interior_material_slot": 1,
    "shade_smooth": True,
    "harden_boundary": True,
    "seed": 0,
    "interior_detail": False,
    "detail_noise_scale": 0.1,
    "detail_noise_strength": 0.25,
    "edge_mask_min": 0.1,
    "edge_mask_max": 0.2,
    "edge_damage": False,
    "voxel_size": 0.028,
    "edge_subdivisions": 0,
    "surface_detail_ratio": 20,
    "avoid_interior": True,
    "edge_damage_material_slot": 2,
    "edge_shade_smooth": True,
    "edge_harden_boundary": True,
    "damage_depth": -0.03,
    "edge_noise_scale": 1.5,
    "edge_noise_strength": 0.5,
    "micro_noise_scale": 8.0,
    "micro_noise_strength": 0.02,
    "macro_noise_scale": 1.0,
    "macro_noise_strength": 0.2,
    "edge_seed": 0,
    "mask_min_x": False,
    "mask_max_x": False,
    "mask_min_y": False,
    "mask_max_y": False,
    "mask_min_z": False,
    "mask_max_z": False,
    "mask_distance": 0.2,
    "debug_explode": False,
    "debug_delete_height": 1.0,
    "debug_split_geometry": 0.0,
    "material_style": "STONE_INTERIOR",
    "interior_material": None,
    "edge_damage_material": None,
    "auto_solidify": False,
    "solidify_thickness": 0.04,
    "finish_normals": True,
}

PRESETS = {
    "CONCRETE_BLOCK": {
        "enable_fracture": True, "method": "AUTO", "iterations": 3, "resolution": 28,
        "noise_scale": 0.35, "noise_strength": 0.38, "hairline_strength": 0.006,
        "interior_detail": True, "detail_noise_scale": 0.12, "detail_noise_strength": 0.22,
        "edge_damage": True, "voxel_size": 0.028, "edge_subdivisions": 0, "surface_detail_ratio": 22,
        "damage_depth": -0.028, "edge_noise_scale": 1.6, "edge_noise_strength": 0.48,
        "micro_noise_strength": 0.018, "macro_noise_strength": 0.18, "avoid_interior": True,
        "material_style": "CONCRETE_CHIP", "finish_normals": True,
    },
    "STONE_RUINS": {
        "enable_fracture": True, "method": "AUTO", "iterations": 4, "resolution": 32,
        "noise_scale": 0.28, "noise_strength": 0.52, "hairline_strength": 0.008,
        "interior_detail": True, "detail_noise_scale": 0.1, "detail_noise_strength": 0.3,
        "edge_damage": True, "voxel_size": 0.028, "edge_subdivisions": 0, "surface_detail_ratio": 18,
        "damage_depth": -0.042, "edge_noise_scale": 1.35, "edge_noise_strength": 0.55,
        "micro_noise_strength": 0.022, "macro_noise_strength": 0.24, "avoid_interior": True,
        "mask_min_z": True, "mask_distance": 0.15,
        "material_style": "STONE_INTERIOR", "finish_normals": True,
    },
    "SHATTERED_PILLAR": {
        "enable_fracture": True, "method": "AUTO", "iterations": 4, "resolution": 28,
        "random_offset": 0.25, "random_rotation": 0.28,
        "noise_scale": 0.32, "noise_strength": 0.48, "hairline_strength": 0.010,
        "interior_detail": True, "detail_noise_scale": 0.12, "detail_noise_strength": 0.28,
        "edge_damage": True, "voxel_size": 0.028, "edge_subdivisions": 0, "surface_detail_ratio": 20,
        "damage_depth": -0.036, "edge_noise_scale": 1.45, "edge_noise_strength": 0.52,
        "micro_noise_strength": 0.02, "macro_noise_strength": 0.22, "avoid_interior": True,
        "mask_min_z": True, "mask_distance": 0.12,
        "material_style": "STONE_INTERIOR", "finish_normals": True,
    },
    "SUBTLE_EDGE_WEAR": {
        "enable_fracture": False, "interior_detail": False,
        "edge_damage": True, "voxel_size": 0.026, "edge_subdivisions": 0, "surface_detail_ratio": 24,
        "damage_depth": -0.022, "edge_noise_scale": 1.8, "edge_noise_strength": 0.42,
        "micro_noise_strength": 0.015, "macro_noise_strength": 0.15,
        "avoid_interior": False, "mask_min_z": True, "mask_distance": 0.12,
        "material_style": "CONCRETE_CHIP", "finish_normals": True,
    },
    "MANUAL_SLICE": {
        "enable_fracture": True, "method": "MANUAL",
        "cut_position": [0.0, 0.0, 0.0], "cut_rotation_deg": [0.0, 14.0, 0.0],
        "resolution": 28, "noise_scale": 0.35, "noise_strength": 0.38,
        "hairline_strength": 0.008, "interior_detail": True, "detail_noise_scale": 0.12,
        "detail_noise_strength": 0.24, "edge_damage": False,
        "material_style": "STONE_INTERIOR", "finish_normals": True,
    },
    "MOLTEN_CRACK": {
        "enable_fracture": True, "method": "AUTO", "iterations": 4, "resolution": 28,
        "noise_scale": 0.35, "noise_strength": 0.45, "hairline_strength": 0.012,
        "interior_detail": True, "detail_noise_scale": 0.12, "detail_noise_strength": 0.22,
        "edge_damage": False, "debug_explode": True, "debug_delete_height": 1.0,
        "debug_split_geometry": 0.03,
        "material_style": "MOLTEN_GLOW", "finish_normals": True,
    },
}

PRESET_NAMES = tuple(PRESETS.keys()) + ("CUSTOM",)

MATERIAL_STYLE_SPECS = {
    "STONE_INTERIOR": {
        "name": "Angelo_Fracture_Stone", "edge_name": "Angelo_Fracture_Stone_Edge",
        "base_color": (0.34, 0.32, 0.29, 1.0), "edge_color": (0.42, 0.40, 0.37, 1.0),
        "roughness": 0.88, "bump_scale": 24.0, "bump_strength": 0.28, "emission": None,
    },
    "CONCRETE_CHIP": {
        "name": "Angelo_Fracture_Concrete", "edge_name": "Angelo_Fracture_Concrete_Edge",
        "base_color": (0.50, 0.48, 0.44, 1.0), "edge_color": (0.58, 0.56, 0.52, 1.0),
        "roughness": 0.90, "bump_scale": 34.0, "bump_strength": 0.32, "emission": None,
    },
    "MOLTEN_GLOW": {
        "name": "Angelo_Fracture_Molten", "edge_name": "Angelo_Fracture_Molten_Edge",
        "base_color": (0.09, 0.04, 0.02, 1.0), "edge_color": (0.16, 0.14, 0.13, 1.0),
        "roughness": 0.72, "bump_scale": 18.0, "bump_strength": 0.22,
        "emission": (1.0, 0.26, 0.03, 1.0), "emission_strength": 6.5,
    },
    "KEEP_EXISTING": None,
}
MATERIAL_STYLE_NAMES = tuple(MATERIAL_STYLE_SPECS.keys())

MANUAL_CUT_ORIENTATIONS = {
    "HORIZONTAL": [0.0, 0.0, 0.0],
    "VERTICAL_X": [0.0, 90.0, 0.0],
    "VERTICAL_Y": [90.0, 0.0, 0.0],
    "DIAGONAL": [0.0, 35.0, 20.0],
}

# ── Typed action schemas (strict, nullable, documented) ─────────────────────

def _desc(schema, text):
    out = dict(schema)
    out["description"] = text
    return out


FRACTURE_EDGE_DAMAGE_SCHEMA = obj({
    "operation": enum(["APPLY", "UPDATE", "RESEED", "REMOVE"], "APPLY"),
    "preset": _desc(enum(list(PRESET_NAMES), "CONCRETE_BLOCK"),
                    "Look preset (CONCRETE_BLOCK, STONE_RUINS, SHATTERED_PILLAR, SUBTLE_EDGE_WEAR, MANUAL_SLICE, MOLTEN_CRACK, CUSTOM)."),
    "reset": _desc(nullable(boolean(False)), "When true on APPLY, resets existing modifier settings from preset/defaults."),
    "enable_fracture": nullable(boolean(True)),
    "method": _desc(nullable(enum(["AUTO", "MANUAL"], "AUTO")), "AUTO Voronoi-like split or MANUAL interactive 3D cut plane."),
    "cut_orientation": _desc(nullable(enum(list(MANUAL_CUT_ORIENTATIONS.keys()), "HORIZONTAL")),
                             "Named angle preset for MANUAL cut plane (overrides cut_rotation_deg if omitted)."),
    "cut_center": _desc(nullable(enum(["BBOX", "ORIGIN"], "BBOX")), "BBOX centers MANUAL cut plane on local bounds; ORIGIN uses [0,0,0]."),
    "cut_position": _desc(nullable(vector(limit=10000)), "Local-space MANUAL cut plane point (meters)."),
    "cut_rotation_deg": _desc(nullable(vector(limit=360)), "Local-space MANUAL cut plane Euler angles (degrees)."),
    "iterations": _desc(nullable(integer(1, 8)), "Auto split depth (~2^n pieces; 3..5 recommended)."),
    "resolution": _desc(nullable(integer(8, 100)), "Cutter grid density (higher = sharper jagged edges)."),
    "random_offset": nullable(number(0.0, 1.0)),
    "random_rotation": nullable(number(0.0, 1.0)),
    "noise_scale": nullable(number(0.05, 20.0)),
    "noise_strength": nullable(number(0.0, 2.0)),
    "hairline_strength": _desc(nullable(number(0.0, 0.05)), "Subtle crack inset depth in meters (0.005..0.015)."),
    "shade_smooth": nullable(boolean(True)),
    "harden_boundary": nullable(boolean(True)),
    "seed": nullable(integer(-100000, 100000)),
    "interior_detail": nullable(boolean(False)),
    "detail_noise_scale": nullable(number(0.001, 20.0)),
    "detail_noise_strength": nullable(number(0.0, 0.5)),
    "edge_mask_min": nullable(number(0.0, 0.5)),
    "edge_mask_max": nullable(number(0.0, 1.0)),
    "edge_damage": nullable(boolean(False)),
    "voxel_size": _desc(nullable(number(0.012, 0.25)), "Relative SDF voxel size (smaller = finer chips; auto-clamped for responsiveness)."),
    "edge_subdivisions": nullable(integer(0, 3)),
    "surface_detail_ratio": nullable(number(0.0, 50.0)),
    "avoid_interior": nullable(boolean(True)),
    "edge_shade_smooth": nullable(boolean(True)),
    "edge_harden_boundary": nullable(boolean(True)),
    "chip_depth": _desc(nullable(number(0.0, 0.35)), "Positive edge chip depth in meters (preferred over signed damage_depth)."),
    "damage_depth": _desc(nullable(number(-0.5, 0.25)), "Signed SDF edge offset in meters (negative chips inward; auto-clamped to mesh extent)."),
    "edge_noise_scale": nullable(number(0.1, 20.0)),
    "edge_noise_strength": nullable(number(0.0, 2.0)),
    "micro_noise_scale": nullable(number(0.5, 50.0)),
    "micro_noise_strength": nullable(number(0.0, 1.0)),
    "macro_noise_scale": nullable(number(0.1, 20.0)),
    "macro_noise_strength": nullable(number(0.0, 1.0)),
    "edge_seed": nullable(integer(-100000, 100000)),
    "mask_min_x": nullable(boolean(False)),
    "mask_max_x": nullable(boolean(False)),
    "mask_min_y": nullable(boolean(False)),
    "mask_max_y": nullable(boolean(False)),
    "mask_min_z": nullable(boolean(False)),
    "mask_max_z": nullable(boolean(False)),
    "mask_distance": nullable(number(0.0, 2.0)),
    "debug_explode": nullable(boolean(False)),
    "debug_delete_height": nullable(number(0.0, 1.0)),
    "debug_split_geometry": nullable(number(0.0, 2.0)),
    "material_style": _desc(nullable(enum(list(MATERIAL_STYLE_NAMES), "STONE_INTERIOR")),
                            "Material preset appended to dedicated slots without clobbering existing materials."),
    "interior_material": nullable(text(128)),
    "edge_damage_material": nullable(text(128)),
    "interior_material_slot": _desc(nullable(integer(0, 31)), "Explicit slot index for interior faces (default: auto-appended safe slot)."),
    "edge_damage_material_slot": _desc(nullable(integer(0, 31)), "Explicit slot index for chipped edge faces (default: auto-appended safe slot)."),
    "auto_solidify": nullable(boolean(False)),
    "solidify_thickness": nullable(number(0.005, 0.5)),
    "finish_normals": nullable(boolean(True)),
})

FRACTURE_BAKE_SHARDS_SCHEMA = obj({
    "collection_name": nullable(text(128)),
    "add_rigid_body": _desc(boolean(False), "Attach Active Rigid Body physics to each baked shard."),
    "collision_shape": _desc(enum(["MESH", "CONVEX_HULL"], "MESH"),
                             "MESH avoids concave interpenetration explosions; CONVEX_HULL is faster for game export."),
    "rigid_body_start": _desc(enum(["ACTIVE", "DEACTIVATED"], "ACTIVE"),
                              "DEACTIVATED keeps fractured pieces standing until struck."),
    "density_kg_m3": number(100.0, 20000.0, 2400.0),
    "explode": _desc(number(0.0, 2.0, 0.0), "Optional world-space radial separation offset in meters."),
    "keep_source_hidden": boolean(True),
    "replace_existing": _desc(boolean(False), "Remove previous shards in the target collection before baking."),
    "overflow_policy": _desc(enum(["REFUSE", "LARGEST"], "REFUSE"),
                             "REFUSE errors if pieces > max_shards; LARGEST keeps biggest fragments by volume."),
    "max_shards": integer(2, 128, 64),
})

FRACTURE_DAMAGE_SCHEMAS = {
    "fracture_edge_damage": FRACTURE_EDGE_DAMAGE_SCHEMA,
    "fracture_bake_shards": FRACTURE_BAKE_SHARDS_SCHEMA,
}
FRACTURE_DAMAGE_CREATE_KINDS = frozenset()
FRACTURE_DAMAGE_SCENE_KINDS = frozenset()
FRACTURE_DAMAGE_GEOMETRY_KEEPS = frozenset({"fracture_edge_damage", "fracture_bake_shards"})

FRACTURE_DAMAGE_MUTATIONS = {
    "fracture_edge_damage": ("object", "mesh", "modifiers", "materials"),
    "fracture_bake_shards": ("object", "mesh", "modifiers", "materials"),
}

FRACTURE_DAMAGE_NOTES = {
    "fracture_edge_damage": (
        "Non-destructive procedural fracture, chipped edge wear, manual 3D cut planes, and glowing cracks. "
        "Use fracture_edge_damage for art-directed static breakage, ruins, chipping, and slicing; use "
        "material_fracture_sim for impact/ballistic glass shatter; use voronoi_fracture for convex Voronoi chunks. "
        "Precedence: defaults -> existing (UPDATE/RESEED) -> preset -> explicit. Existing user material slots are preserved."
    ),
    "fracture_bake_shards": (
        "Bake evaluated Fracture & Edge Damage islands into real watertight shard objects with volume-weighted "
        "origins, preserved UVs/sharp edges/materials, and optional stable MESH or CONVEX_HULL Rigid Body physics."
    ),
}

FRACTURE_RULES = (
    "fracture_edge_damage works non-destructively on closed manifold meshes (preserves existing material slots; "
    "pass auto_solidify=true for open shells). Use positive chip_depth (meters) for edge chipping, UPDATE/RESEED "
    "to preserve untouched settings, and fracture_bake_shards to convert islands into real rigid-body shards."
)
