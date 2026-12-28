# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``bake_skew_cage_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

BAKE_SKEW_CAGE_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "MATCH_BY_NAME",
    "AUTO_CAGE",
    "AUTO_UNSKEW",
    "PAINT",
    "SET_REGION_WEIGHTS",
    "BAKE_PREVIEW",
    "RESET",
)
PAINT_CHANNELS = ("OFFSET", "SKEW")
RECEIPT_MODES = ("SUMMARY", "FULL")

_STROKE_PT_SCHEMA = obj(
    {
        "position": array(number(-1e5, 1e5), 3, 3),
        "radius_m": number(1e-4, 100.0, 0.15),
        "value": number(0.0, 1.0, 1.0),
        "strength": number(0.0, 1.0, 1.0),
    },
    ["position"],
)

BAKE_SKEW_CAGE_SCHEMA = obj(
    {
        "operation": enum(BAKE_SKEW_CAGE_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "high_objects": array(text(64), 0, 256, []),
        "channel": enum(PAINT_CHANNELS, "SKEW"),
        "strokes": array(_STROKE_PT_SCHEMA, 0, 256, []),
        "vertex_indices": array(integer(0, 10000000), 0, 50000, []),
        "weight_value": number(0.0, 1.0, 1.0),
        "max_offset_mm": number(0.1, 5000.0, 50.0),
        "margin_ratio": number(1.0, 3.0, 1.2),
        "angle_thresh_deg": number(5.0, 89.0, 30.0),
        "preview_samples": integer(64, 16384, 1024),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

BAKE_SKEW_CAGE_SCHEMAS = {"bake_skew_cage_ops": BAKE_SKEW_CAGE_SCHEMA}
BAKE_SKEW_CAGE_SCENE_KINDS = {"bake_skew_cage_ops"}
BAKE_SKEW_CAGE_MUTATIONS = {
    "bake_skew_cage_ops": ("object", "mesh"),
}
BAKE_SKEW_CAGE_GEOMETRY_KEEPS = frozenset()
BAKE_SKEW_CAGE_NOTES = {
    "bake_skew_cage_ops": (
        "Use for interactive Marmoset-grade paintable bake cages (per-vertex Angelo_CageOffset & Angelo_BakeSkew "
        "vertex groups), per-corner skew-blended ray directions (zero vertex-normal averaging skew), explode-free "
        "_low/_high Match-by-Name pairing, auto-unskew detection, and BVH ray-miss/backface bake verification · "
        "Not for full AI/scan retopo+delight+ORM pipeline -> game_ready_pipeline."
    ),
}

__all__ = (
    "BAKE_SKEW_CAGE_GEOMETRY_KEEPS",
    "BAKE_SKEW_CAGE_MUTATIONS",
    "BAKE_SKEW_CAGE_NOTES",
    "BAKE_SKEW_CAGE_OPS",
    "BAKE_SKEW_CAGE_SCENE_KINDS",
    "BAKE_SKEW_CAGE_SCHEMA",
    "BAKE_SKEW_CAGE_SCHEMAS",
    "PAINT_CHANNELS",
)
