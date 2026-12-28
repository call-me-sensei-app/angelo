# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Visual Material Manager & Duplicate/Slot Cleaner (NO_NUMPY_OK)."""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    nullable,
    obj,
    text,
)

MATERIAL_MANAGER_OPS = (
    "LIST",
    "FIND_DUPLICATES",
    "ASSIGN",
    "CONSOLIDATE",
    "PURGE_SLOTS",
    "SELECT_USERS",
    "SET_VIEW",
    "CLEAR_VIEW",
)

MATERIAL_VIEW_MODES = ("DEFAULT", "CLAY", "WIREFRAME", "TEXEL_DENSITY")

FORCE_PAIR_SCHEMA = obj({
    "keep": text(64, "Material"),
    "merge": text(64, "Material.001"),
}, required=("keep", "merge"))

MATERIAL_MANAGER_SCHEMA = obj({
    "operation": enum(MATERIAL_MANAGER_OPS, "LIST"),
    "query": nullable(text(64)),
    "material_name": nullable(text(64)),
    "materials": array(text(64), 0, 128, []),
    "target_objects": array(text(64), 0, 128, []),
    "plan_hash": nullable(text(64)),
    "force_pairs": array(FORCE_PAIR_SCHEMA, 0, 64, []),
    "only_numbered_suffix": boolean(False),
    "view_mode": enum(MATERIAL_VIEW_MODES, "CLAY"),
}, required=("operation",))

MATERIAL_MANAGER_SCHEMAS = {"material_manager_ops": MATERIAL_MANAGER_SCHEMA}
MATERIAL_MANAGER_SCENE_KINDS = {"material_manager_ops"}
MATERIAL_MANAGER_MUTATIONS = {"material_manager_ops": ("scene", "object", "mesh", "materials")}
MATERIAL_MANAGER_READ_ONLY_OPS = frozenset({"LIST", "FIND_DUPLICATES"})
MATERIAL_MANAGER_GEOMETRY_KEEPS = set()
MATERIAL_MANAGER_NOTES = {
    "material_manager_ops": (
        "material_manager_ops: Searchable Visual Material Manager & Duplicate/Slot Cleaner — structural backward "
        "node-graph duplicate detection (never auto-merges animated, driven, linked or distinct .001 materials), "
        "plan_hash-guarded consolidation via user_remap, GeoNodes-safe unused slot purge, Select Objects Using Material, "
        "and lossless viewport-only Clay/Wireframe/Texel-Density overrides."
    ),
}
