# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``roads_facades_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

ROADS_FACADES_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "BUILD_ROADS",
    "EDIT_NODE",
    "GRADE",
    "PLACE_PROPS",
    "BIND_FACADE",
    "REBUILD",
)
PROP_TYPES = ("STREETLIGHT", "GUARDRAIL", "BOLLARD", "TREE_PIT")
RECEIPT_MODES = ("SUMMARY", "FULL")

_NODE_SCHEMA = obj(
    {
        "id": text(32),
        "position": array(number(-1e5, 1e5), 3, 3),
        "roundabout_radius_m": nullable(number(2.0, 100.0)),
    },
    ["id", "position"],
)

_EDGE_SCHEMA = obj(
    {
        "id": text(32),
        "start": text(32),
        "end": text(32),
        "waypoints": array(array(number(-1e5, 1e5), 3, 3), 0, 128, []),
        "width_m": number(1.5, 40.0, 7.0),
        "lanes": integer(1, 8, 2),
        "curb_height_m": number(0.0, 0.5, 0.15),
        "sidewalk_width_m": number(0.0, 10.0, 1.8),
    },
    ["id", "start", "end"],
)

ROADS_FACADES_SCHEMA = obj(
    {
        "operation": enum(ROADS_FACADES_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "network_name": text(64, "Angelo_Road_Network"),
        "nodes": array(_NODE_SCHEMA, 0, 256, []),
        "edges": array(_EDGE_SCHEMA, 0, 512, []),
        "node_id": nullable(text(32)),
        "new_position": nullable(array(number(-1e5, 1e5), 3, 3)),
        "fillet_radius_m": number(0.5, 30.0, 4.0),
        "spacing_m": number(0.5, 50.0, 2.0),
        "terrain_object": nullable(text(64)),
        "grade_blend_m": number(0.5, 50.0, 4.0),
        "prop_type": enum(PROP_TYPES, "STREETLIGHT"),
        "prop_spacing_m": number(1.0, 100.0, 15.0),
        "facade_name": text(64, "Angelo_Facade"),
        "footprint": array(array(number(-1e4, 1e4), 2, 2), 0, 256, []),
        "closed": boolean(True),
        "floors": integer(1, 100, 4),
        "floor_height_m": number(2.0, 10.0, 3.2),
        "start_len_m": number(0.0, 10.0, 0.8),
        "repeat_len_m": number(0.3, 20.0, 2.4),
        "end_len_m": number(0.0, 10.0, 0.8),
        "stretch_tol_pct": number(1.0, 35.0, 12.0),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

ROADS_FACADES_SCHEMAS = {"roads_facades_ops": ROADS_FACADES_SCHEMA}
ROADS_FACADES_SCENE_KINDS = {"roads_facades_ops"}
ROADS_FACADES_MUTATIONS = {
    "roads_facades_ops": ("scene", "object", "mesh", "modifiers"),
}
ROADS_FACADES_GEOMETRY_KEEPS = frozenset()
ROADS_FACADES_NOTES = {
    "roads_facades_ops": (
        "Use for spline-graph procedural road networks (arc-length RMF ribbons, cusp checks, automatic T/X/Y/Roundabout "
        "curb filleting, non-destructive terrain cut/fill grading, arc-length streetlights/guardrails) and RailClone-style "
        "modular parametric building facades (start/repeat/filler/end bays, non-90° corner miter clipping, stretch budget) · "
        "Not for interior floor-plan rooms -> arch_interior_suite or natural erosion -> terrain_erosion_sim."
    ),
}

__all__ = (
    "PROP_TYPES",
    "ROADS_FACADES_GEOMETRY_KEEPS",
    "ROADS_FACADES_MUTATIONS",
    "ROADS_FACADES_NOTES",
    "ROADS_FACADES_OPS",
    "ROADS_FACADES_SCENE_KINDS",
    "ROADS_FACADES_SCHEMA",
    "ROADS_FACADES_SCHEMAS",
)
