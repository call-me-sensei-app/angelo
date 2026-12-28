# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema and constants for Photo Peel Studio (pure Python, NO_NUMPY_OK)."""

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
from ...image_to_pbr_spec import DISPLACEMENT_MODES, NORMAL_FORMATS, SURFACE_PRESETS

PHOTO_PEEL_SCENE_PROP = "angelo_photo_peel_v1"

PHOTO_PEEL_OPS = (
    "EXTRACT_SWATCH",
    "LIST_SWATCHES",
    "DELETE_SWATCH",
    "SEGMENT_SURFACES",
    "PAINT_SURFACE",
    "PLAN_ATLAS",
    "BUILD_ATLAS",
    "AI_ENHANCE_STATUS",
    "AI_CLEAN_SWATCH",
)

SEAMLESS_MODES = ("OFF", "STITCH", "STAMP")
ASPECT_MODES = ("AUTO", "SQUARE", "SOURCE", "MANUAL")
PAINT_SCOPES = ("ONE_SURFACE", "WHOLE_PART")
FIT_MODES = ("AUTO", "FILL", "REPEAT", "MODEL_UV")
BAKE_TILED_MODES = ("KEEP_TILED", "SQUASH_FIT")
TURN_DEGREES = (0, 90, 180, 270)
EDGE_NAMES = ("top", "right", "bottom", "left")

QUAD_POINT_SCHEMA = array(number(-0.5, 1.5), 2, 2)
QUAD_CORNERS_SCHEMA = nullable(array(QUAD_POINT_SCHEMA, 4, 4))
BEND_POINT_SCHEMA = array(number(-1.0, 1.0), 3, 3)
EDGE_BENDS_SCHEMA = nullable(obj({
    "top": array(BEND_POINT_SCHEMA, 0, 15, []),
    "right": array(BEND_POINT_SCHEMA, 0, 15, []),
    "bottom": array(BEND_POINT_SCHEMA, 0, 15, []),
    "left": array(BEND_POINT_SCHEMA, 0, 15, []),
}))


def normalize_seamless_mode(params):
    """Resolve canonical seamless mode (OFF / STITCH / STAMP) while staying 100% compatible with make_seamless."""
    p = params or {}
    raw = p.get("seamless_mode")
    if raw is not None and str(raw).strip():
        mode = str(raw).strip().upper()
        if mode in SEAMLESS_MODES:
            return mode
    return "STITCH" if bool(p.get("make_seamless", False)) else "OFF"


PHOTO_PEEL_SCHEMA = obj({
    "operation": enum(PHOTO_PEEL_OPS, "LIST_SWATCHES"),
    # Source & extraction
    "swatch_name": nullable(text(64)),
    "filepath": nullable(text(512)),
    "image_name": nullable(text(64)),
    "workspace_root": nullable(text(512)),
    "quad_corners": QUAD_CORNERS_SCHEMA,
    "edge_bends": EDGE_BENDS_SCHEMA,
    "preserve_quad_rotation": boolean(False),
    "aspect_mode": enum(ASPECT_MODES, "AUTO"),
    "output_aspect": number(0.125, 8.0, 1.0),
    "resolution": integer(0, 4096, 1024),
    "surface_type": enum(SURFACE_PRESETS, "AUTO"),
    # Seamless controls (Stitch + Stamp)
    "seamless_mode": enum(SEAMLESS_MODES, "STITCH"),
    "seamless_align": boolean(True),
    "seamless_match_sides": boolean(True),
    "seamless_overlap": number(0.05, 0.45, 0.22),
    "seamless_softness": number(0.0, 1.0, 0.35),
    "seamless_follow_detail": number(0.0, 1.0, 0.65),
    "seamless_seed": integer(0, 999999, 0),
    "stamp_density": number(0.0, 1.0, 0.60),
    "stamp_hardness": number(0.0, 1.0, 0.55),
    "stamp_scatter": number(0.0, 1.0, 0.50),
    "stamp_ragged": number(0.0, 1.0, 0.55),
    "stamp_rotate": boolean(True),
    # PBR tuning
    "delight_strength": nullable(number(0.0, 1.0)),
    "shadow_removal": nullable(number(0.0, 1.0)),
    "specular_removal": nullable(number(0.0, 1.0)),
    "normal_strength": nullable(number(0.0, 5.0)),
    "normal_format": nullable(enum(NORMAL_FORMATS)),
    "displacement_mode": enum(DISPLACEMENT_MODES, "DISPLACEMENT"),
    "displacement_scale": nullable(number(0.0, 0.25)),
    "roughness_base": nullable(number(0.0, 1.0)),
    "ao_strength": number(0.0, 2.0, 1.0),
    "invert_height": boolean(False),
    "generate_metallic": nullable(boolean(False)),
    "pack_images": boolean(True),
    # 3D Model surface segmentation & painting
    "target_object": nullable(text(128)),
    "surface_id": nullable(integer(0, 1000000)),
    "face_index": nullable(integer(0, 5000000)),
    "face_indices": nullable(array(integer(0, 5000000), 0, 500000)),
    "paint_scope": enum(PAINT_SCOPES, "ONE_SURFACE"),
    "crease_degrees": number(1.0, 179.0, 25.0),
    "fit_mode": enum(FIT_MODES, "AUTO"),
    "repeats": number(0.05, 64.0, 1.0),
    "turn_degrees": integer(0, 270, 0),
    "world_scale": number(0.05, 100.0, 1.0),
    "clear": boolean(False),
    "clear_all": boolean(False),
    # Multi-swatch PBR Atlas packing & baking
    "swatch_names": nullable(array(text(64), 0, 64)),
    "atlas_name": nullable(text(64)),
    "atlas_resolution": integer(128, 8192, 2048),
    "power_of_two": boolean(True),
    "padding": integer(0, 64, 8),
    "allow_rotate": boolean(True),
    "output_dir": nullable(text(512)),
    "pack_orm": boolean(True),
    "high_bit_depth": boolean(True),
    "bake_to_mesh": boolean(False),
    "bake_tiled_mode": enum(BAKE_TILED_MODES, "KEEP_TILED"),
    "overwrite": boolean(True),
    # Optional AI Clean Surface (prompts user to enable image-gen provider if none connected)
    "prompt": nullable(text(1000)),
    "connection_id": nullable(text(128)),
    "model_id": nullable(text(128)),
    "confirm_billing": boolean(False),
}, required=("operation",))

PHOTO_PEEL_SCHEMAS = {"photo_peel_ops": PHOTO_PEEL_SCHEMA}
PHOTO_PEEL_SCENE_KINDS = frozenset({"photo_peel_ops"})
PHOTO_PEEL_MUTATIONS = {
    "photo_peel_ops": ("scene", "object", "mesh", "materials", "images"),
}
PHOTO_PEEL_GEOMETRY_KEEPS = frozenset({"photo_peel_ops"})
PHOTO_PEEL_NOTES = {
    "photo_peel_ops": (
        "photo_peel_ops: Peel-style photo-to-3D-texture studio — perspective 4-corner & curved-edge rectification "
        "(Zhang-He auto aspect + anisotropic mipmap warp), Stitch (pattern period align + 2-band DP) & Stamp "
        "(organic irregular patch clone) seamless tiling, 5-map PBR extraction (EXTRACT_SWATCH), crease-angle "
        "surface segmentation & non-destructive upright UV painting onto 3D models (SEGMENT_SURFACES, PAINT_SURFACE), "
        "MaxRects PBR Atlas packing with 90-deg normal rotation & tiled-UV-safe mesh baking (PLAN_ATLAS, BUILD_ATLAS), "
        "and optional AI Clean Surface (AI_ENHANCE_STATUS, AI_CLEAN_SWATCH; prompts user if no image-gen account)."
    ),
}
