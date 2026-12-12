# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts & schemas for 2D Pattern I/O, Pattern Edits, Cylindrical Arrange,
Ease Check, Cloth Diagnosis, Live Drape, and 2D-Authoritative Flat Cloth Retopology.

Imports NO ``bpy`` and NO ``numpy`` (``NO_NUMPY_OK``).
"""

from types import MappingProxyType

from .action_schema_types import (
    NULLABLE_POINTER,
    boolean,
    enum,
    nullable,
    number,
    obj,
    text,
)
from .cloth_fabric_library import FABRIC_PRESETS

NULLABLE_TEXT = nullable(text(128))

PATTERN_UNITS = ("mm", "cm", "m", "in")
UNIT_TO_METERS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254}

PATTERN_EDIT_OPS = (
    "ADD_DART",
    "MOVE_DART",
    "TRUE_MOUTH",
    "SLASH_AND_SPREAD",
    "CUT_ALONG_LINE",
    "EXTEND_OUTLINE",
    "PARALLEL_LINE",
    "ADD_NOTCH",
    "CONVERT_TO_HOLE",
    "SYMMETRIZE_PATTERN",
    "CREATE_PRIMITIVE",
    "CLONE_PATTERN",
    "MIRROR_COPY",
    "ADD_SEAM_MN",
    "MATCH_SEAM_LENGTHS",
    "SET_FOLD_LINE",
    "SET_INTERLINING",
    "ADD_BUTTON_ROW",
    "SET_PIECE_PHYSICS",
    "AUTO_ARRANGE",
    "PART_TO_SEAM",
    "MOVE_OUTSIDE",
    "SETTLE_NO_PENETRATION",
    "BACK_TO_FLAT",
    "BACK_TO_PLACED",
    "MEASURE_EASE",
    "MEASURE_TAPE",
    "DIAGNOSE_CLOTH",
)

SPREAD_MODES = ("FLARE", "GATHERS")
PIECE_STATES = ("ACTIVE", "FROZEN", "OFF")
GUIDE_REGIONS = ("AUTO", "TORSO", "NECK", "ARM_L", "ARM_R", "LEG_L", "LEG_R", "GROUND")
INTERLINING_PRESETS = ("NONE", "LIGHT_FUSIBLE", "MEDIUM_WOVEN", "HEAVY_CANVAS_COLLAR")
TAPE_MODES = ("STRAIGHT", "ALONG_SURFACE", "AROUND_LOOP")
ENDS_MODES = ("OPEN", "CLOSED", "LEFT_ON_TOP", "RIGHT_ON_TOP")
PRIMITIVE_SHAPES = ("RECTANGLE", "ELLIPSE")
MIRROR_PLANES = ("LR", "FB")
SIZE_CHART_PRESETS = ("NONE", "XS", "S", "M", "L", "XL", "ANIME_STANDARD")
STANDARD_SIZE_CHARTS = MappingProxyType({
    "XS": MappingProxyType({"neck": 340.0, "chest_bust": 820.0, "waist": 640.0, "hip": 880.0, "thigh": 500.0}),
    "S": MappingProxyType({"neck": 355.0, "chest_bust": 880.0, "waist": 700.0, "hip": 940.0, "thigh": 530.0}),
    "M": MappingProxyType({"neck": 370.0, "chest_bust": 940.0, "waist": 760.0, "hip": 1000.0, "thigh": 565.0}),
    "L": MappingProxyType({"neck": 390.0, "chest_bust": 1020.0, "waist": 840.0, "hip": 1070.0, "thigh": 605.0}),
    "XL": MappingProxyType({"neck": 410.0, "chest_bust": 1100.0, "waist": 920.0, "hip": 1150.0, "thigh": 645.0}),
    "ANIME_STANDARD": MappingProxyType({"neck": 310.0, "chest_bust": 800.0, "waist": 590.0, "hip": 850.0, "thigh": 470.0}),
})

FLAT_RETOPO_OPS = (
    "PREPARE_GUIDE",
    "ANALYZE_GUIDE",
    "INSET_PIECES",
    "INSET_FOLD_LINES",
    "BUILD_2D_RETOPO",
    "VERIFY_SEAMS",
    "MATCH_SEAMS",
    "SNAP_OUTLINE",
    "CONNECT_ROWS",
    "MIRROR_SYMMETRY",
    "SUBDIVIDE_2D",
    "FIX_QUADS",
    "COLLAPSE_KEEP_UV",
    "MIRROR_UV",
    "SYNC_3D_MIRROR",
    "BAKE_GUIDE_MAPS",
    "FINALIZE_3D",
    "FULL_2D_RETOPO",
)

SEAM_PAIRS_PROP = "angelo_seam_pairs"
PIECE_PHYSICS_PROP = "angelo_piece_physics"
FLAT_GUIDE_PROP = "angelo_flat_retopo_guide"
FLAT_RETOPO_PROP = "angelo_flat_retopo_2d"
FLAT_SK_NAME = "UVMap_Flattened"
ATTR_STRETCH_MAP = "angelo_stretch_map"
ATTR_SAG_MAP = "angelo_sag_map"
ATTR_DRAPE_MAP = "angelo_drape_map"
ATTR_FOLD_CREASE = "angelo_fold_crease"

GARMENT_PATTERN_TOOLS_SCHEMA = obj({
    "operation": enum(PATTERN_EDIT_OPS, "DIAGNOSE_CLOTH"),
    "body_object": NULLABLE_POINTER,
    "fabric_preset": enum(FABRIC_PRESETS, "COTTON_POPLIN"),
    "guide_region": enum(GUIDE_REGIONS, "AUTO"),
    "around_deg": number(-360.0, 360.0, 0.0),
    "height_frac": number(0.0, 1.0, 0.5),
    "wrap_ratio": number(0.1, 1.0, 0.48),
    "clearance_mm": number(0.5, 40.0, 6.0),
    "dart_width_mm": number(4.0, 120.0, 24.0),
    "dart_depth_mm": number(10.0, 250.0, 80.0),
    "spread_mode": enum(SPREAD_MODES, "FLARE"),
    "spread_mm": number(5.0, 250.0, 45.0),
    "offset_mm": number(2.0, 120.0, 18.0),
    "cut_axis": enum(("X", "Y", "Z"), "X"),
    "elastic_shrink": number(0.5, 1.25, 1.0),
    "strengthen_factor": number(1.0, 20.0, 1.0),
    "piece_state": enum(PIECE_STATES, "ACTIVE"),
    "interlining_preset": enum(INTERLINING_PRESETS, "NONE"),
    "fold_angle_deg": number(0.0, 180.0, 90.0),
    "fold_direction": enum(("MOUNTAIN", "VALLEY"), "MOUNTAIN"),
    "tape_mode": enum(TAPE_MODES, "STRAIGHT"),
    "ends_mode": enum(ENDS_MODES, "OPEN"),
    "keep_side": enum(("LEFT", "RIGHT"), "LEFT"),
    "size_chart": enum(SIZE_CHART_PRESETS, "NONE"),
    "primitive_shape": enum(PRIMITIVE_SHAPES, "RECTANGLE"),
    "width_mm": number(30.0, 2000.0, 320.0),
    "height_mm": number(30.0, 2000.0, 440.0),
    "mirror_plane": enum(MIRROR_PLANES, "LR"),
    "sew_to_source": boolean(False),
    "install_overlay": boolean(False),
}, required=("operation",))

GARMENT_FLAT_RETOPO_SCHEMA = obj({
    "operation": enum(FLAT_RETOPO_OPS, "FULL_2D_RETOPO"),
    "guide_object": NULLABLE_POINTER,
    "spacing_mm": number(5.0, 120.0, 28.0),
    "crease_angle_deg": number(10.0, 85.0, 28.0),
    "weld_mm": number(0.1, 15.0, 2.5),
    "output_name": NULLABLE_TEXT,
}, required=("operation",))

GARMENT_PATTERN_SCHEMAS = {
    "garment_pattern_tools": GARMENT_PATTERN_TOOLS_SCHEMA,
    "garment_flat_retopo": GARMENT_FLAT_RETOPO_SCHEMA,
}

GARMENT_PATTERN_KINDS = frozenset(GARMENT_PATTERN_SCHEMAS)

GARMENT_PATTERN_MUTATIONS = {
    "garment_pattern_tools": ("object", "mesh"),
    "garment_flat_retopo": ("object", "mesh"),
}

MODE_FIELDS = MappingProxyType({
    "ADD_DART": ((), ("dart_width_mm", "dart_depth_mm")),
    "MOVE_DART": ((), ("around_deg",)),
    "TRUE_MOUTH": ((), ()),
    "SLASH_AND_SPREAD": ((), ("spread_mode", "spread_mm")),
    "CUT_ALONG_LINE": ((), ("cut_axis",)),
    "EXTEND_OUTLINE": ((), ("offset_mm",)),
    "PARALLEL_LINE": ((), ("offset_mm",)),
    "ADD_NOTCH": ((), ("height_frac",)),
    "CONVERT_TO_HOLE": ((), ()),
    "SYMMETRIZE_PATTERN": ((), ("keep_side",)),
    "CREATE_PRIMITIVE": ((), ("primitive_shape", "width_mm", "height_mm", "fabric_preset")),
    "CLONE_PATTERN": ((), ("sew_to_source",)),
    "MIRROR_COPY": ((), ("mirror_plane",)),
    "ADD_SEAM_MN": ((), ("body_object",)),
    "MATCH_SEAM_LENGTHS": ((), ("body_object",)),
    "SET_FOLD_LINE": ((), ("fold_angle_deg", "fold_direction")),
    "SET_INTERLINING": ((), ("interlining_preset",)),
    "ADD_BUTTON_ROW": ((), ("body_object",)),
    "SET_PIECE_PHYSICS": ((), ("elastic_shrink", "strengthen_factor", "piece_state")),
    "AUTO_ARRANGE": (("body_object",), ("guide_region", "around_deg", "height_frac", "wrap_ratio", "ends_mode", "clearance_mm")),
    "PART_TO_SEAM": (("body_object",), ("clearance_mm",)),
    "MOVE_OUTSIDE": (("body_object",), ("clearance_mm",)),
    "SETTLE_NO_PENETRATION": (("body_object",), ("clearance_mm",)),
    "BACK_TO_FLAT": ((), ()),
    "BACK_TO_PLACED": ((), ()),
    "MEASURE_EASE": (("body_object",), ("size_chart",)),
    "MEASURE_TAPE": ((), ("tape_mode",)),
    "DIAGNOSE_CLOTH": ((), ("body_object", "install_overlay")),
})

GARMENT_PATTERN_NOTES = {
    "garment_pattern_tools": (
        "garment_pattern_tools: 2D tailoring edits & cloth diagnostics. Key fields by operation (* required): "
        "ADD_DART(dart_width_mm dart_depth_mm); MOVE_DART(around_deg); SLASH_AND_SPREAD(spread_mode spread_mm); "
        "CUT_ALONG_LINE(cut_axis); EXTEND_OUTLINE/PARALLEL_LINE(offset_mm); CREATE_PRIMITIVE(primitive_shape width_mm height_mm); "
        "CLONE_PATTERN(sew_to_source); MIRROR_COPY(mirror_plane); SET_PIECE_PHYSICS(elastic_shrink strengthen_factor piece_state); "
        "AUTO_ARRANGE(body_object* guide_region around_deg height_frac wrap_ratio ends_mode clearance_mm); "
        "MEASURE_EASE(body_object* size_chart); MEASURE_TAPE(tape_mode); DIAGNOSE_CLOTH(body_object install_overlay)."
    ),
    "garment_flat_retopo": (
        "garment_flat_retopo: 2D-authoritative flat cloth retopology — read-only ops (ANALYZE_GUIDE, VERIFY_SEAMS, "
        "BAKE_GUIDE_MAPS) never modify target; build/edit/sync/finalize ops honor optional guide_object & output_name."
    ),
}


def canonical_garment_pattern_tools(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] is not None and params["body_object"] == target:
        raise ValueError("garment_pattern_tools body_object must differ from target")
    if params["operation"] in ("AUTO_ARRANGE", "MEASURE_EASE") and params["body_object"] is None:
        raise ValueError("garment_pattern_tools %s requires body_object" % params["operation"])


def canonical_garment_flat_retopo(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["guide_object"] is not None and params["guide_object"] == target:
        raise ValueError("garment_flat_retopo guide_object must differ from target")


def garment_pattern_spec_rules():
    return {
        "garment_pattern_tools": canonical_garment_pattern_tools,
        "garment_flat_retopo": canonical_garment_flat_retopo,
    }


def garment_pattern_references(operation):
    if operation["kind"] not in GARMENT_PATTERN_KINDS:
        return []
    params = operation["parameters"]
    refs = []
    if operation["kind"] == "garment_pattern_tools" and params.get("body_object") is not None:
        refs.append(params["body_object"])
    elif operation["kind"] == "garment_flat_retopo" and params.get("guide_object") is not None:
        refs.append(params["guide_object"])
    return refs


def garment_pattern_work_counts(kind, _params, base_counts):
    v, e, f = base_counts
    if kind not in GARMENT_PATTERN_KINDS:
        return v, e, f
    return v * 2, e * 2, f * 2
