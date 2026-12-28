# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``cad_sketcher_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

CAD_SKETCHER_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "SKETCH_EDIT",
    "CONSTRAIN",
    "SET_VARIABLE",
    "SOLVE",
    "FEATURE",
    "REBUILD",
    "EXPORT",
)
ENTITY_TYPES = ("POINT", "LINE", "CIRCLE", "ARC", "RECT")
CONSTRAINT_TYPES = (
    "FIXED",
    "COINCIDENT",
    "HORIZONTAL",
    "VERTICAL",
    "DISTANCE",
    "POINT_ON_LINE",
    "PARALLEL",
    "PERPENDICULAR",
    "EQUAL",
    "ANGLE",
    "RADIUS",
    "CONCENTRIC",
    "TANGENT",
    "SYMMETRIC",
)
FEATURE_ACTIONS = ("ADD", "EDIT", "SUPPRESS", "REORDER")
FEATURE_TYPES = (
    "EXTRUDE",
    "REVOLVE",
    "SHELL",
    "FILLET",
    "CHAMFER",
    "LINEAR_PATTERN",
    "CIRCULAR_PATTERN",
    "MIRROR",
    "BOOLEAN_CUT",
    "BOOLEAN_UNION",
)
EXPORT_FORMATS = ("STL", "STEP", "3MF")
SKETCH_PLANES = ("XY", "XZ", "YZ")
RECEIPT_MODES = ("SUMMARY", "FULL")

_POINT_SCHEMA = obj(
    {
        "id": text(32),
        "x_mm": number(-1e6, 1e6, 0.0),
        "y_mm": number(-1e6, 1e6, 0.0),
        "fixed": boolean(False),
    },
    ["id"],
)

_ENTITY_SCHEMA = obj(
    {
        "id": text(32),
        "type": enum(ENTITY_TYPES, "LINE"),
        "p0": nullable(text(32)),
        "p1": nullable(text(32)),
        "center": nullable(text(32)),
        "radius_mm": nullable(number(0.01, 1e6)),
        "width_mm": nullable(number(0.01, 1e6)),
        "height_mm": nullable(number(0.01, 1e6)),
        "start_deg": number(-360.0, 360.0, 0.0),
        "end_deg": number(-360.0, 360.0, 360.0),
        "construction": boolean(False),
    },
    ["id", "type"],
)

_CONSTRAINT_SCHEMA = obj(
    {
        "id": text(32),
        "type": enum(CONSTRAINT_TYPES, "DISTANCE"),
        "entities": array(text(32), 1, 6, []),
        "value": nullable(number(-1e6, 1e6)),
        "expr": nullable(text(128)),
    },
    ["id", "type", "entities"],
)

CAD_SKETCHER_SCHEMA = obj(
    {
        "operation": enum(CAD_SKETCHER_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "part_name": text(64, "Angelo_CAD_Part"),
        "plane": enum(SKETCH_PLANES, "XY"),
        "points": array(_POINT_SCHEMA, 0, 512, []),
        "entities": array(_ENTITY_SCHEMA, 0, 512, []),
        "constraints": array(_CONSTRAINT_SCHEMA, 0, 1024, []),
        "replace_sketch": boolean(False),
        "variable_name": nullable(text(48)),
        "variable_expr": nullable(text(128)),
        "variables": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": {"oneOf": [number(-1e6, 1e6), text(128)]},
            "maxProperties": 64,
        },
        "feature_action": enum(FEATURE_ACTIONS, "ADD"),
        "feature_id": nullable(text(48)),
        "feature_type": enum(FEATURE_TYPES, "EXTRUDE"),
        "depth_mm": number(0.05, 100000.0, 20.0),
        "revolve_deg": number(1.0, 360.0, 360.0),
        "revolve_axis": enum(("X", "Y"), "Y"),
        "thickness_mm": number(0.05, 1000.0, 2.0),
        "radius_mm": number(0.05, 1000.0, 2.0),
        "segments": integer(1, 32, 4),
        "count": integer(1, 128, 3),
        "spacing_mm": number(0.1, 10000.0, 25.0),
        "axis": enum(("X", "Y", "Z"), "X"),
        "cutter_object": nullable(text(64)),
        "suppressed": boolean(False),
        "new_index": nullable(integer(0, 256)),
        "export_format": enum(EXPORT_FORMATS, "STEP"),
        "output_path": nullable(text(512)),
        "drag_weight": number(0.0, 1.0, 1e-4),
        "max_iters": integer(5, 200, 60),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

CAD_SKETCHER_SCHEMAS = {"cad_sketcher_ops": CAD_SKETCHER_SCHEMA}
CAD_SKETCHER_SCENE_KINDS = {"cad_sketcher_ops"}
CAD_SKETCHER_MUTATIONS = {
    "cad_sketcher_ops": ("scene", "object", "mesh"),
}
CAD_SKETCHER_GEOMETRY_KEEPS = frozenset()
CAD_SKETCHER_NOTES = {
    "cad_sketcher_ops": (
        "Use for 2D constraint-solved parametric CAD sketching (COINCIDENT, HORIZONTAL, VERTICAL, PARALLEL, "
        "PERPENDICULAR, EQUAL, TANGENT, CONCENTRIC, SYMMETRIC, DISTANCE, RADIUS, ANGLE, FIXED) with AST-safe "
        "parametric variables, SVD DOF/conflict diagnostics, non-destructive feature history (EXTRUDE, REVOLVE, "
        "SHELL, FILLET, CHAMFER, PATTERNS, MIRROR, BOOLEAN) and STEP/STL/3MF export · "
        "Not for architectural rooms -> arch_interior_suite or 3D print overhang/hollowing -> print_prep_ops."
    ),
}

__all__ = (
    "CAD_SKETCHER_GEOMETRY_KEEPS",
    "CAD_SKETCHER_MUTATIONS",
    "CAD_SKETCHER_NOTES",
    "CAD_SKETCHER_OPS",
    "CAD_SKETCHER_SCENE_KINDS",
    "CAD_SKETCHER_SCHEMA",
    "CAD_SKETCHER_SCHEMAS",
    "CONSTRAINT_TYPES",
    "ENTITY_TYPES",
    "EXPORT_FORMATS",
    "FEATURE_ACTIONS",
    "FEATURE_TYPES",
)
