# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for End-to-End AI / Scan Mesh -> Game-Ready Pipeline (NO_NUMPY_OK)."""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

GAME_READY_OPS = ("INSPECT", "PLAN", "RUN", "PACK_CHANNELS", "RESTORE")
GAME_READY_STAGES = ("DELIGHT", "AUTO_SEAM", "RETOPO", "UV_PACK", "CAGE_BAKE", "PACK_CHANNELS")
GAME_READY_ENGINES = ("UNREAL", "UNITY_HDRP", "UNITY_URP", "GODOT")

GAME_READY_SCHEMA = obj({
    "operation": enum(GAME_READY_OPS, "INSPECT"),
    "source": nullable(text(64)),
    "target_object": nullable(text(64)),
    "stages": array(enum(GAME_READY_STAGES, "RETOPO"), 0, 8, []),
    "target_tris": integer(64, 500000, 4000),
    "sharp_angle_deg": number(10.0, 89.0, 35.0),
    "uv_margin": number(0.001, 0.08, 0.012),
    "texture_size": integer(64, 4096, 512),
    "cage_margin_m": number(0.0005, 0.5, 0.03),
    "delight_strength": number(0.0, 1.0, 0.85),
    "delight_min_r2": number(0.0, 0.95, 0.15),
    "engine": enum(GAME_READY_ENGINES, "UNREAL"),
    "output_dir": nullable(text(512)),
    "overwrite": boolean(False),
    "triangulate_lowpoly": boolean(True),
    # Optional explicit map paths for standalone PACK_CHANNELS
    "ao_path": nullable(text(512)),
    "roughness_path": nullable(text(512)),
    "metallic_path": nullable(text(512)),
    "normal_path": nullable(text(512)),
    "detail_mask_value": number(0.0, 1.0, 0.5),
}, required=("operation",))

GAME_READY_SCHEMAS = {"game_ready_pipeline": GAME_READY_SCHEMA}
GAME_READY_SCENE_KINDS = {"game_ready_pipeline"}
GAME_READY_MUTATIONS = {"game_ready_pipeline": ("scene", "object", "mesh", "materials", "images")}
GAME_READY_READ_ONLY_OPS = frozenset({"INSPECT", "PLAN"})
GAME_READY_GEOMETRY_KEEPS = set()
GAME_READY_NOTES = {
    "game_ready_pipeline": (
        "game_ready_pipeline: non-destructive AI/Scan mesh -> Game-Ready pipeline chaining Surface-SH Albedo "
        "Delighting (strips baked Meshy/Tripo/Hunyuan/3DGS shadows), Sharp-Edge Auto-Seam, Quad Retopo, UV Pack, "
        "Self-Intersection-Safe Auto-Extruded Cage Normal/AO/Roughness Baking, and Unreal/Unity/Godot ORM/MaskMap packing."
    ),
}
