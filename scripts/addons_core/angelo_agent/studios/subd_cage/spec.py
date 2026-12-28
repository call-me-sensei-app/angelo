# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``subd_cage_ops`` (Low-LoD SubD Control Cages & Topology Auditor, NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

SUBD_CAGE_OPS = (
    "AUDIT",
    "RECONSTRUCT_CAGE",
    "ADD_HOLDING_LOOPS",
    "SET_CREASE",
    "SET_BEVEL_WEIGHT",
    "FLOW_CONNECT",
    "CONVERT_BAKED_BEVEL",
)
SUBD_EDGE_SUPPORT_MODES = ("BEVEL_WEIGHT", "HOLDING_LOOPS", "CREASE")
SUBD_SYMMETRY_MODES = ("NONE", "X", "Y", "Z", "XY", "XZ", "YZ")

SUBD_CAGE_SCHEMA = obj({
    "operation": enum(SUBD_CAGE_OPS, "AUDIT"),
    "target_object": nullable(text(128)),
    "reference_object": nullable(text(128)),
    "target_faces": integer(32, 100000, 1500),
    "sharp_angle_deg": number(5.0, 175.0, 32.0),
    "edge_support": enum(SUBD_EDGE_SUPPORT_MODES, "BEVEL_WEIGHT"),
    "holding_offset_m": number(1e-5, 2.0, 0.015),
    "crease_weight": number(0.0, 1.0, 0.85),
    "bevel_weight": number(0.0, 1.0, 1.0),
    "bevel_width_m": number(1e-5, 1.0, 0.008),
    "bevel_segments": integer(1, 8, 2),
    "viewport_levels": integer(0, 4, 0),
    "render_levels": integer(0, 6, 2),
    "symmetry": enum(SUBD_SYMMETRY_MODES, "NONE"),
    "curvature_weight": number(0.0, 1.0, 0.35),
    "strip_baked_bevels": boolean(True),
    "try_reverse_subd": boolean(True),
    "max_deviation_pct": number(0.05, 20.0, 2.5),
    "attach_subsurf": boolean(True),
    "keep_original": boolean(False),
    "edge_indices": nullable(array(integer(0, 10_000_000), 0, 8192)),
    "flow_strength": number(0.0, 1.0, 0.85),
    "dry_run": boolean(True),
}, required=("operation",))

SUBD_CAGE_SCHEMAS = {"subd_cage_ops": SUBD_CAGE_SCHEMA}
SUBD_CAGE_SCENE_KINDS = frozenset({"subd_cage_ops"})
SUBD_CAGE_CREATE_KINDS = frozenset()
SUBD_CAGE_MUTATIONS = {"subd_cage_ops": ("object", "mesh", "modifiers")}
SUBD_CAGE_GEOMETRY_KEEPS = frozenset({"subd_cage_ops"})
SUBD_CAGE_NOTES = {
    "subd_cage_ops": (
        "Low-LoD SubD control-cage authoring, bought-asset reconstruction (reverse-SubD + C++ quad retopology + "
        "non-destructive Bevel/Crease/Holding Loops + render-time GPU SubD), and read-only SubD topology auditor."
    ),
}


def subd_cage_spec_rules():
    def _canon(result, _raw):
        p = result["parameters"]
        if p["viewport_levels"] > p["render_levels"] and p["render_levels"] > 0:
            p["viewport_levels"] = min(p["viewport_levels"], p["render_levels"])
    return {"subd_cage_ops": _canon}
