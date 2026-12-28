# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for VRChat / VTuber / Game Avatar 1-Click Optimizer (NO_NUMPY_OK)."""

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

AVATAR_OPT_OPS = (
    "ANALYZE",
    "DETECT_HIDDEN",
    "PLAN_ATLAS",
    "APPLY_MASK",
    "BUILD_ATLAS",
    "BUILD_EXPORT_COPY",
    "RESTORE",
)

AVATAR_PLATFORMS = ("VRCHAT_PC", "VRCHAT_QUEST", "VRM_VTUBER", "UNITY_MOBILE")
AVATAR_MASK_MODES = ("TOGGLEABLE_MASK", "UV_TILE_DISCARD", "MTOON_ALPHA", "BAKED_OUTFIT")

AVATAR_OPT_SCHEMA = obj({
    "operation": enum(AVATAR_OPT_OPS, "ANALYZE"),
    "body": nullable(text(64)),
    "garments": array(text(64), 0, 32, []),
    "target_objects": array(text(64), 0, 64, []),
    "platform": enum(AVATAR_PLATFORMS, "VRCHAT_PC"),
    "mode": enum(AVATAR_MASK_MODES, "TOGGLEABLE_MASK"),
    "margin_mm": number(0.5, 100.0, 18.0),
    "hit_threshold": number(0.4, 1.0, 0.85),
    "erode_rings": integer(0, 6, 2),
    "discard_tile_u": integer(1, 8, 1),
    "vertex_group_name": text(64, "Angelo_HiddenUnderCloth"),
    "atlas_size": integer(256, 4096, 2048),
    "atlas_padding_px": integer(0, 32, 4),
    "clamp_tiled_uvs": boolean(False),
    "output_dir": nullable(text(512)),
    "overwrite": boolean(False),
    "export_copy_name": nullable(text(64)),
}, required=("operation",))

AVATAR_OPT_SCHEMAS = {"avatar_optimize_ops": AVATAR_OPT_SCHEMA}
AVATAR_OPT_SCENE_KINDS = {"avatar_optimize_ops"}
AVATAR_OPT_MUTATIONS = {"avatar_optimize_ops": ("scene", "object", "mesh", "materials", "modifiers", "images")}
AVATAR_OPT_READ_ONLY_OPS = frozenset({"ANALYZE", "DETECT_HIDDEN", "PLAN_ATLAS"})
AVATAR_OPT_GEOMETRY_KEEPS = set()
AVATAR_OPT_NOTES = {
    "avatar_optimize_ops": (
        "avatar_optimize_ops: 1-click VRChat/VTuber/Game Avatar Optimizer — hemisphere-raycast occluded "
        "body-under-clothing detection with 2-ring erosion, non-destructive TOGGLEABLE_MASK / UV_TILE_DISCARD / "
        "MTOON_ALPHA or shape-key-preserving BAKED_OUTFIT export copy, smart non-rotating PBR/MToon Texture Atlas "
        "Merger, and versioned VRChat PC/Quest/VRM performance rank audit."
    ),
}
