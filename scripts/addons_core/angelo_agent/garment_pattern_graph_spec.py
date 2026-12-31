# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts & typed v3.0.0 schema for Declarative 2D Pattern Graph Garments (NO_NUMPY_OK).

Model-facing schema only (no UI translation strings). Enables coding agents and the interactive
2D Pattern CAD Editor to create, inspect, patch, stitch, assign per-panel Linear/Non-Linear
KES-inspired fabrics, snapshot, and GPU-simulate arbitrary multi-panel garments.
"""

from .action_schema_types import (
    ALIAS,
    NULLABLE_POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    stated,
    text,
)
from .cloth_fabric_kes import FABRIC_BEHAVIORS
from .cloth_fabric_library import FABRIC_PRESETS, LAYER_ORDER_MAX, LAYER_ORDER_MIN
from .studios.tailor.spec import SEAM_ALLOWANCE_MODES, SEAM_ALLOWANCE_SIDES, SEAM_FOLD_DIRECTIONS

PATTERN_GRAPH_PROP = "angelo_pattern_graph"
PATTERN_SNAPSHOTS_PROP = "angelo_pattern_snapshots"
SNAPSHOT_SK_PREFIX = "AngeloSnap_"

PATTERN_GRAPH_OPS = (
    "BUILD",
    "PRESET_TEMPLATE",
    "EDIT_PANEL",
    "DELETE_PANEL",
    "ADD_SEAM",
    "EDIT_SEAM",
    "REMOVE_SEAM",
    "SET_PANEL_FABRIC",
    "SIMULATE",
    "SNAPSHOT",
    "INSPECT",
    "SUGGEST_SEAMS",
    "APPLY_SEAM",
    "TAILOR_INSPECT",
)

PATTERN_TEMPLATES = (
    "PULLOVER_HOODIE",
    "TAILORED_JACKET",
    "PLEATED_DRESS",
    "CARGO_PANTS",
    "KIMONO_JACKET",
)

PATTERN_TEMPLATE_PANEL_COUNTS = {
    "PULLOVER_HOODIE": 11,
    "TAILORED_JACKET": 6,
    "PLEATED_DRESS": 4,
    "CARGO_PANTS": 6,
    "KIMONO_JACKET": 6,
}

PLACEMENT_REGIONS = (
    "TORSO_FRONT",
    "TORSO_BACK",
    "HOOD_L",
    "HOOD_R",
    "ARM_L",
    "ARM_R",
    "LEG_L",
    "LEG_R",
    "WAIST_FRONT",
    "WAIST_BACK",
    "CUFF_L",
    "CUFF_R",
    "POCKET_FRONT",
    "POCKET_LEG_L",
    "POCKET_LEG_R",
    "COLLAR",
    "FLAT",
    "CUSTOM_3D",
)

SEAM_KINDS = ("STITCH", "ZIPPER", "BUTTONS", "FOLD")
SNAPSHOT_MODES = ("SAVE", "RESTORE", "LIST", "DELETE")
INSPECT_DETAILS = ("STANDARD", "COMPACT")

_PT2 = array(number(-3000.0, 3000.0), 2, 2)
_PT3 = array(number(-3000.0, 3000.0), 3, 3)
_RGBA = array(number(0.0, 1.0), 4, 4)

_INTERNAL_LINE_SCHEMA = obj({
    "name": text(32),
    "points_mm": array(_PT2, 2, 32),
}, required=("name", "points_mm"))

# Wrap panel fields in stated() so EDIT_PANEL patches NEVER overwrite omitted fields with schema defaults.
_PANEL_SCHEMA = stated(obj({
    "id": text(48),
    "outline_mm": array(_PT2, 3, 96),
    "curve_smooth": integer(0, 3, 0),
    "grain_angle_deg": number(-180.0, 180.0, 0.0),
    "fabric_preset": enum(FABRIC_PRESETS, "COTTON_JERSEY"),
    "behavior": enum(FABRIC_BEHAVIORS, "LINEAR"),
    "color": nullable(_RGBA),
    "elastic_shrink": number(0.5, 1.25, 1.0),
    "placement": enum(PLACEMENT_REGIONS, "TORSO_FRONT"),
    "around_deg": nullable(number(-360.0, 360.0)),
    "height_frac": nullable(number(0.0, 1.0)),
    "offset_mm": nullable(_PT3),
    "clearance_mm": number(1.0, 40.0, 6.0),
    "layer_order": integer(LAYER_ORDER_MIN, LAYER_ORDER_MAX, 1),
    "puckering": number(0.0, 1.0, 0.0),
    "interlining": nullable(text(32)),
    "anchor_weight": nullable(number(0.0, 1.0)),
    "internal_lines": array(_INTERNAL_LINE_SCHEMA, 0, 16, []),
}, required=("id",)))

_REVERSED_SCHEMA = {"oneOf": [{"type": "boolean"}, {"type": "string", "enum": ["AUTO"]}], "default": False}

_SEAM_SCHEMA = stated(obj({
    "id": nullable(text(48)),
    "panel_a": text(48),
    "edge_a": nullable(array(integer(0, 255), 2, 2)),
    "internal_line_a": nullable(text(32)),
    "panel_b": text(48),
    "edge_b": nullable(array(integer(0, 255), 2, 2)),
    "internal_line_b": nullable(text(32)),
    "reversed": _REVERSED_SCHEMA,
    "seam_kind": enum(SEAM_KINDS, "STITCH"),
    "puckering": number(0.0, 1.0, 0.0),
    "elastic_ratio": number(0.5, 1.3, 1.0),
    "planned_ba_ratio": number(0.25, 4.0, 1.0),
    "zipper_open": number(0.0, 1.0, 0.0),
    "button_count": integer(1, 16, 4),
    # Signed dihedral target deg: + = valley/outward fold (collar/lapel roll), - = mountain/inward fold.
    "fold_angle_deg": number(-180.0, 180.0, 90.0),
    "fold_stiffness_mult": nullable(number(0.5, 40.0)),
    "allowance_mode": enum(SEAM_ALLOWANCE_MODES, "NONE"),
    "allowance_width_mm": number(2.0, 45.0, 12.0),
    "allowance_side": enum(SEAM_ALLOWANCE_SIDES, "BOTH"),
    "seam_fold_deg": nullable(number(-180.0, 180.0)),
    "fold_direction": enum(SEAM_FOLD_DIRECTIONS, "OUTWARD"),
}, required=("panel_a", "panel_b")))

_FABRIC_OVERRIDES_SCHEMA = obj({
    "gsm": nullable(number(25.0, 950.0)),
    "thickness_mm": nullable(number(0.08, 6.0)),
    "friction_skin": nullable(number(0.05, 0.98)),
    "friction_cloth": nullable(number(0.05, 0.98)),
    "damping": nullable(number(0.01, 0.95)),
    "stretch_warp_nm": nullable(number(10.0, 12000.0)),
    "stretch_weft_nm": nullable(number(10.0, 12000.0)),
    "shear_nm": nullable(number(2.0, 6000.0)),
    "bend_warp_unm": nullable(number(0.2, 1500.0)),
    "bend_weft_unm": nullable(number(0.2, 1500.0)),
    "bend_bias_unm": nullable(number(0.2, 1500.0)),
    "nonlinear_beta": nullable(number(0.0, 8.0)),
    "bend_nonlinear": nullable(number(0.0, 6.0)),
    "puckering": nullable(number(0.0, 1.0)),
    "puckering_wavelength_mm": nullable(number(6.0, 80.0)),
    "elastic_shrink": nullable(number(0.5, 1.25)),
    "strain_limit": nullable(number(1.02, 1.50)),
    "thicken_collision_only": nullable(boolean(False)),
    "color": nullable(_RGBA),
})

GARMENT_PATTERN_GRAPH_SCHEMA = obj({
    "operation": enum(PATTERN_GRAPH_OPS, "INSPECT"),
    "alias": ALIAS,
    "garment_object": NULLABLE_POINTER,
    "body_object": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    "name": nullable(text(64)),
    "template": enum(PATTERN_TEMPLATES, "PULLOVER_HOODIE"),
    "mesh_resolution_mm": nullable(number(4.0, 45.0)),
    "panels": array(_PANEL_SCHEMA, 0, 24, []),
    "seams": array(_SEAM_SCHEMA, 0, 64, []),
    "panel_id": nullable(text(48)),
    "seam_id": nullable(text(48)),
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
    "behavior": nullable(enum(FABRIC_BEHAVIORS)),
    "fabric_overrides": nullable(_FABRIC_OVERRIDES_SCHEMA),
    "clear_overrides": boolean(False),
    "simulate": boolean(False),
    "sim_frames": integer(1, 120, 36),
    "substeps": integer(1, 12, 4),
    "iterations": integer(2, 24, 6),
    "thicken_collision_only": boolean(False),
    "snapshot_mode": enum(SNAPSHOT_MODES, "LIST"),
    "snapshot_name": nullable(text(48)),
    "detail": enum(INSPECT_DETAILS, "STANDARD"),
    "max_ease_pct": number(1.0, 100.0, 35.0),
    "max_gap_m": number(0.02, 2.0, 0.45),
    "suggestion_handle": nullable(text(96)),
    "expected_revision": nullable(text(32)),
    "verts_a": array(integer(0, 1000000), 0, 2048, []),
    "verts_b": array(integer(0, 1000000), 0, 2048, []),
    "seam_pairs": array(array(integer(0, 1000000), 2, 2), 0, 2048, []),
    "reversed_b": boolean(False),
    "seam_kind": enum(SEAM_KINDS, "STITCH"),
    "allowance_mode": nullable(enum(SEAM_ALLOWANCE_MODES)),
    "allowance_width_mm": nullable(number(2.0, 45.0)),
    "allowance_side": enum(SEAM_ALLOWANCE_SIDES, "BOTH"),
    "seam_fold_deg": nullable(number(-180.0, 180.0)),
    "fold_direction": enum(SEAM_FOLD_DIRECTIONS, "OUTWARD"),
    "fold_stiffness_mult": number(0.5, 40.0, 10.0),
}, required=("operation",))

GARMENT_PATTERN_GRAPH_SCHEMAS = {"garment_pattern_graph": GARMENT_PATTERN_GRAPH_SCHEMA}
GARMENT_PATTERN_GRAPH_SCENE_KINDS = frozenset(GARMENT_PATTERN_GRAPH_SCHEMAS)
GARMENT_PATTERN_GRAPH_MUTATIONS = {
    "garment_pattern_graph": ("scene", "object", "mesh", "materials", "vertex_groups"),
}
GARMENT_PATTERN_GRAPH_GEOMETRY_KEEPS = frozenset(GARMENT_PATTERN_GRAPH_SCHEMAS)
GARMENT_PATTERN_GRAPH_NOTES = {
    "garment_pattern_graph": (
        "garment_pattern_graph: 2D pattern-graph garment builder & KES GPU drape. Ops: BUILD (outline_mm CCW, "
        "edge_a=[i0,i1]|internal_line_*, reversed=true|false|'AUTO', seam_kind=STITCH|ZIPPER|BUTTONS|FOLD, planned_ba_ratio), "
        "PRESET_TEMPLATE (PULLOVER_HOODIE, TAILORED_JACKET, PLEATED_DRESS, CARGO_PANTS; alias), EDIT_PANEL, DELETE_PANEL, "
        "ADD_SEAM, EDIT_SEAM, REMOVE_SEAM, SET_PANEL_FABRIC, SIMULATE (sim_frames, substeps), SNAPSHOT (SAVE|RESTORE|LIST|DELETE), "
        "INSPECT, SUGGEST_SEAMS (read-only ease GREEN/AMBER/RED), APPLY_SEAM, TAILOR_INSPECT (read-only); "
        "seams support allowance_mode=NONE|PRESSED_OPEN|TO_ONE_SIDE|FELLED|FRENCH, allowance_width_mm, seam_fold_deg."
    ),
}


def canonical_garment_pattern_graph(result, _raw=None):
    params = result["parameters"]
    op = params["operation"]
    if op == "BUILD":
        if not params["panels"]:
            raise ValueError("garment_pattern_graph BUILD requires at least 1 panel in panels")
        for p in params["panels"]:
            if "outline_mm" not in p or not p["outline_mm"]:
                raise ValueError("garment_pattern_graph BUILD panel %r requires outline_mm" % (p.get("id"),))
    if op in ("EDIT_PANEL", "DELETE_PANEL", "ADD_SEAM", "EDIT_SEAM", "REMOVE_SEAM",
              "SET_PANEL_FABRIC", "SIMULATE", "SNAPSHOT", "INSPECT", "SUGGEST_SEAMS",
              "APPLY_SEAM", "TAILOR_INSPECT"):
        if params["garment_object"] is None:
            raise ValueError("garment_pattern_graph %s requires garment_object" % op)
    if op == "EDIT_PANEL" and not params["panels"] and params["mesh_resolution_mm"] is None:
        raise ValueError("garment_pattern_graph EDIT_PANEL requires panels patch or mesh_resolution_mm")
    if op == "DELETE_PANEL" and not params["panel_id"]:
        raise ValueError("garment_pattern_graph DELETE_PANEL requires panel_id")
    if op == "ADD_SEAM" and not params["seams"]:
        raise ValueError("garment_pattern_graph ADD_SEAM requires at least 1 seam in seams")
    if op == "EDIT_SEAM" and not params["seams"]:
        raise ValueError("garment_pattern_graph EDIT_SEAM requires seams with matching id")
    if op == "REMOVE_SEAM" and not params["seam_id"]:
        raise ValueError("garment_pattern_graph REMOVE_SEAM requires seam_id")
    if op == "SET_PANEL_FABRIC" and params["fabric_preset"] is None and params["fabric_overrides"] is None and params["behavior"] is None and not params["clear_overrides"]:
        raise ValueError("garment_pattern_graph SET_PANEL_FABRIC requires fabric_preset, behavior, fabric_overrides, or clear_overrides")
    if op == "SNAPSHOT" and params["snapshot_mode"] in ("SAVE", "RESTORE", "DELETE") and not params["snapshot_name"]:
        raise ValueError("garment_pattern_graph SNAPSHOT %s requires snapshot_name" % params["snapshot_mode"])
    for s in params["seams"] or ():
        if not s.get("internal_line_a") and s.get("edge_a") is None:
            raise ValueError("Seam on panel %r requires edge_a or internal_line_a" % (s.get("panel_a"),))
        if not s.get("internal_line_b") and s.get("edge_b") is None:
            raise ValueError("Seam on panel %r requires edge_b or internal_line_b" % (s.get("panel_b"),))
    g, b, a = params["garment_object"], params["body_object"], params["armature"]
    if g is not None and b is not None and g == b:
        raise ValueError("garment_pattern_graph garment_object and body_object must differ")
    if g is not None and a is not None and g == a:
        raise ValueError("garment_pattern_graph garment_object and armature must differ")


def garment_pattern_graph_spec_rules():
    return {"garment_pattern_graph": canonical_garment_pattern_graph}


def garment_pattern_graph_references(operation):
    if operation.get("kind") != "garment_pattern_graph":
        return []
    params = operation.get("parameters") or {}
    return [params[k] for k in ("garment_object", "body_object", "armature") if params.get(k) is not None]


def _estimate_polygon_area_mm2(outline_mm):
    n = len(outline_mm)
    if n < 3:
        return 0.0
    acc = sum(float(outline_mm[i][0]) * float(outline_mm[(i + 1) % n][1])
              - float(outline_mm[(i + 1) % n][0]) * float(outline_mm[i][1]) for i in range(n))
    return abs(0.5 * acc)


def garment_pattern_graph_work_counts(kind, params, base_counts):
    if kind != "garment_pattern_graph":
        return None
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    op = str((params or {}).get("operation") or "INSPECT").upper()
    if op in ("INSPECT", "SUGGEST_SEAMS", "TAILOR_INSPECT") or (op == "SNAPSHOT" and str((params or {}).get("snapshot_mode") or "LIST").upper() == "LIST"):
        return v, e, f
    res_mm = max(4.0, float((params or {}).get("mesh_resolution_mm") or 18.0))
    tri_area_mm2 = 0.433 * res_mm * res_mm
    panels = (params or {}).get("panels") or ()
    if panels:
        total_mm2 = sum(max(1000.0, _estimate_polygon_area_mm2(p.get("outline_mm") or ())) for p in panels)
    else:
        n_p = PATTERN_TEMPLATE_PANEL_COUNTS.get(str((params or {}).get("template") or "PULLOVER_HOODIE").upper(), 8)
        total_mm2 = n_p * 120000.0
    est_f = int(min(500000, max(200, total_mm2 / max(tri_area_mm2, 1.0))))
    return max(v, est_f // 2), max(e, int(est_f * 1.5)), max(f, est_f)
