# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Daily-Driver DCC Parity tools (NO_NUMPY_OK)."""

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

DCC_PARITY_OPS = (
    "PRESERVE_UVS",
    "SOFT_SELECTION_HEATMAP",
    "APPLY_MODIFIERS_KEEP_SHAPE_KEYS",
    "SURFACE_INSPECTION",
    "MOVE_BY_BASEPOINT",
    "CUTTER_LIST",
    "CUTTER_ADD",
    "CUTTER_SET",
    "CUTTER_APPLY",
    "MODIFIER_MOVE",
    "NODE_PREVIEW",
)

INSPECTION_MODES = ("ZEBRA_STRIPES", "MEAN_CURVATURE", "GAUSSIAN_CURVATURE", "DRAFT_ANGLE", "CLEAR")
FALLOFF_TYPES = ("SMOOTH", "SPHERE", "ROOT", "INVERSE_SQUARE", "SHARP", "LINEAR", "CONSTANT")
CUTTER_MODES = ("DIFFERENCE", "UNION", "INTERSECT", "SLICE", "INSET_PANEL")
MODIFIER_MOVE_DIRS = ("TOP", "BOTTOM", "UP", "DOWN", "ISOLATE", "UNISOLATE")

DCC_PARITY_SCHEMA = obj({
    "operation": enum(DCC_PARITY_OPS, "PRESERVE_UVS"),
    "target_object": nullable(text(64)),
    "target_objects": array(text(64), 0, 64, []),
    "enabled": boolean(True),
    "keep_connected": boolean(True),
    "soft_radius": number(0.01, 50.0, 0.5),
    "soft_falloff": enum(FALLOFF_TYPES, "SMOOTH"),
    "soft_center": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "modifier_names": array(text(64), 0, 32, []),
    "inspection_mode": enum(INSPECTION_MODES, "ZEBRA_STRIPES"),
    "zebra_stripes": integer(4, 64, 18),
    "draft_angle_deg": number(0.5, 45.0, 3.0),
    "pull_axis": array(number(-1.0, 1.0), 3, 3, [0.0, 0.0, 1.0]),
    # Hard-surface Quick-Stack (#10)
    "source_point": nullable(array(number(-1e5, 1e5), 3, 3)),
    "target_point": nullable(array(number(-1e5, 1e5), 3, 3)),
    "offset": array(number(-1e5, 1e5), 3, 3, [0.0, 0.0, 0.0]),
    "cutter": nullable(text(64)),
    "cutter_mode": enum(CUTTER_MODES, "DIFFERENCE"),
    "auto_bevel": boolean(True),
    "bevel_width": number(0.0002, 0.5, 0.01),
    "bevel_segments": integer(1, 8, 2),
    "modifier_name": nullable(text(64)),
    "modifier_move": enum(MODIFIER_MOVE_DIRS, "TOP"),
    "material_name": nullable(text(64)),
    "node_name": nullable(text(64)),
    "socket_index": integer(0, 16, 0),
    "force_preview": boolean(False),
}, required=("operation",))

DCC_PARITY_SCHEMAS = {"dcc_parity_tools": DCC_PARITY_SCHEMA}
DCC_PARITY_SCENE_KINDS = {"dcc_parity_tools"}
DCC_PARITY_MUTATIONS = {"dcc_parity_tools": ("scene", "object", "mesh", "materials", "modifiers")}
DCC_PARITY_NOTES = {
    "dcc_parity_tools": (
        "dcc_parity_tools: daily-driver Maya/Max/Plasticity/CAD parity — Preserve UVs, Soft Selection heatmap, "
        "Apply Modifiers Keeping Shape Keys, Zebra/Curvature/Draft-Angle shaders, CAD Basepoint Snapping, "
        "Live Boolean Cutter Manager (MANIFOLD/EXACT + auto-bevel + weighted normals + Slice/Inset), "
        "Modifier Stack Jump/Isolate, and built-in Shader Node Preview."
    ),
}
DCC_PARITY_GEOMETRY_KEEPS = set()
