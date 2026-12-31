# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python typed node/socket catalog for the Unified Simulation Pipeline Graph IR (NO_NUMPY_OK)."""

from ...ui_text import n_
from ..airflow.spec import (
    AIRFLOW_BACKENDS,
    AIRFLOW_PRESETS,
    FLOW_VIEW_MODES,
    NOZZLE_SHAPES,
    RECIPE_TARGET_PARAMS,
    SLICE_AXES,
    VELOCITY_SPACES,
)
from ..tailor.spec import (
    SEAM_ALLOWANCE_MODES,
    SEAM_ALLOWANCE_SIDES,
    SEAM_FOLD_DIRECTIONS,
    TRIM_TACK_KINDS,
)

PIPELINE_SCHEMA_VERSION = 1
PIPELINE_PROP = "angelo_sim_pipeline_v1"
RESULTS_PROP = "angelo_sim_results_v1"
SCENE_TREE_PROP = "angelo_sim_nodetree_name"
SIM_TREE_IDNAME = "AngeloSimNodeTree"
DEFAULT_SIM_TREE_NAME = "Angelo_Sim_Pipeline"
MAX_STORED_RESULTS = 20

# Typed sockets with SI units & Blender 5.3 NodeSocket identifiers + RGBA theme colors.
SOCKET_SPECS = {
    "GEOMETRY": {
        "bl_idname": "AngeloSimSocketGeometry",
        "label": n_("Geometry"),
        "unit": "m",
        "color": (0.18, 0.78, 0.56, 1.0),
    },
    "SEAM": {
        "bl_idname": "AngeloSimSocketSeam",
        "label": n_("Seam & Tailor"),
        "unit": "N/m",
        "color": (0.94, 0.58, 0.18, 1.0),
    },
    "FIELD": {
        "bl_idname": "AngeloSimSocketField",
        "label": n_("Airflow Field"),
        "unit": "m/s",
        "color": (0.24, 0.62, 0.96, 1.0),
    },
    "RESULT": {
        "bl_idname": "AngeloSimSocketResult",
        "label": n_("Solve Result"),
        "unit": "frames",
        "color": (0.76, 0.36, 0.92, 1.0),
    },
    "SCALAR": {
        "bl_idname": "AngeloSimSocketScalar",
        "label": n_("Scalar"),
        "unit": "1",
        "color": (0.65, 0.65, 0.68, 1.0),
    },
}


def _sock(name, stype, label, *, multi=False):
    return {"name": name, "type": stype, "label": label, "multi": bool(multi)}


# Complete 16-node catalog covering 100% of Tailor + Airflow + Exact IPC + Adaptive Refine + Finished View + Flow View.
NODE_CATALOG = {
    "GARMENT_INPUT": {
        "label": n_("Garment Mesh"),
        "category": "INPUTS",
        "column": 0,
        "inputs": (),
        "outputs": (_sock("geometry", "GEOMETRY", n_("Garment")),),
        "defaults": {"object": "", "fabric_preset": "COTTON_POPLIN", "thickness_mm": 0.5, "pin_group": "angelo_pin"},
    },
    "BODY_COLLIDER": {
        "label": n_("Body Collider"),
        "category": "INPUTS",
        "column": 0,
        "inputs": (),
        "outputs": (_sock("geometry", "GEOMETRY", n_("Collider")),),
        "defaults": {"object": "", "friction": 0.35, "contact_gap_mm": 1.0},
    },
    "HAIR_GROOM": {
        "label": n_("Hair Groom"),
        "category": "INPUTS",
        "column": 0,
        "inputs": (),
        "outputs": (_sock("geometry", "GEOMETRY", n_("Hair")),),
        "defaults": {"object": "", "stiffness": 1.0, "drag_coeff": 1.0},
    },
    "SEAM_PAIR": {
        "label": n_("Seam Pair"),
        "category": "TAILOR",
        "column": 1,
        "inputs": (_sock("geometry", "GEOMETRY", n_("Garment")),),
        "outputs": (_sock("seam", "SEAM", n_("Seam")), _sock("geometry", "GEOMETRY", n_("Garment"))),
        "defaults": {"seam_id": "seam_1", "kind": "SEAM", "pair_count": 0, "rest_length_m": 0.0},
    },
    "SEAM_ALLOWANCE": {
        "label": n_("Seam Allowance"),
        "category": "TAILOR",
        "column": 1,
        "inputs": (_sock("seam", "SEAM", n_("Seam")),),
        "outputs": (_sock("seam", "SEAM", n_("Seam")),),
        "defaults": {
            "target_object": "", "seam_id": "seam_1", "allowance_mode": "PRESSED_OPEN", "allowance_width_mm": 12.0,
            "allowance_side": "BOTH", "seam_fold_deg": None, "fold_direction": "OUTWARD", "fold_stiffness_mult": 10.0,
        },
    },
    "TOPSTITCH": {
        "label": n_("Topstitch"),
        "category": "TAILOR",
        "column": 1,
        "inputs": (_sock("seam", "SEAM", n_("Seam")),),
        "outputs": (_sock("seam", "SEAM", n_("Seam")),),
        "defaults": {"topstitch_id": "topstitch_1", "preset": "LOCKSTITCH", "stretch_nm": 1200.0, "bend_multiplier": 1.8},
    },
    "TRIM_TACK": {
        "label": n_("Trim Tack"),
        "category": "TAILOR",
        "column": 1,
        "inputs": (_sock("geometry", "GEOMETRY", n_("Garment")),),
        "outputs": (_sock("seam", "SEAM", n_("Tack")),),
        "defaults": {"tack_id": "tack_1", "kind": "BUTTON", "mass_g": 3.0, "tack_object": "", "anchor_tri": 0},
    },
    "WAIST_HOLD": {
        "label": n_("Waist Hold"),
        "category": "TAILOR",
        "column": 1,
        "inputs": (_sock("geometry", "GEOMETRY", n_("Garment")), _sock("body", "GEOMETRY", n_("Body"))),
        "outputs": (_sock("seam", "SEAM", n_("Hold")),),
        "defaults": {"body_object": "", "pin_group": "angelo_pin", "hold_stiffness": 850.0, "hold_damping": 0.18},
    },
    "AIR_NOZZLE": {
        "label": n_("Air Nozzle"),
        "category": "AIRFLOW",
        "column": 0,
        "inputs": (),
        "outputs": (_sock("field", "FIELD", n_("Nozzle")),),
        "defaults": {
            "id": "", "shape": "CONE", "object": "", "position": None, "direction": None,
            "velocity_mps": [0.0, 0.0, 8.0], "velocity_space": "LOCAL", "radius_m": 0.08,
            "length_m": 0.45, "slot_height_m": 0.04, "spread_rad": 0.2, "strength": 0.88,
            "swirl_rad_s": 0.0, "falloff": 0.25, "follow_transform": True, "inherit_motion": False, "active": True,
            "start_frame": 1, "end_frame": 1000000,
        },
    },
    "FIELD_EXPR": {
        "label": n_("Field Expression"),
        "category": "AIRFLOW",
        "column": 1,
        "inputs": (_sock("field", "FIELD", n_("Field")),),
        "outputs": (_sock("field", "FIELD", n_("Field")),),
        "defaults": {"parameter": "wind_speed", "curve_preset": "STEADY", "output_node": "", "nodes": []},
    },
    "AIR_DOMAIN": {
        "label": n_("Airflow Domain"),
        "category": "AIRFLOW",
        "column": 1,
        "inputs": (_sock("nozzles", "FIELD", n_("Nozzles"), multi=True), _sock("field_expr", "FIELD", n_("Field Expr"), multi=True)),
        "outputs": (_sock("airflow", "FIELD", n_("Airflow")),),
        "defaults": {
            "enabled": True, "preset": "WIND_TUNNEL", "backend": "AUTO", "cell_size_m": 0.06,
            "max_cells": 262144, "air_density": 1.225, "ambient_wind": [3.0, 0.0, 0.0],
            "vorticity": 0.35, "viscosity": 1.5e-5, "cloth_permeability": 0.05,
            "cloth_drag_coeff": 1.2, "hair_drag_coeff": 1.1, "hair_sheltering": 0.45,
            "two_way": True, "use_bfecc": True, "substeps": 2, "pressure_iters": 24,
            "domain_padding_m": 0.35, "domain_bounds": None, "buoyancy": 0.0, "cache_path": "",
            "flow_view_mode": "OFF", "slice_axis": "Y", "slice_fraction": 0.5,
            "streamline_count": 36, "tracer_count": 96,
            "verify_recipe_digest": False, "strict_frame": False, "keep_for_render": False,
        },
    },
    "COUPLED_IPC_SOLVE": {
        "label": n_("Coupled Exact IPC Solve"),
        "category": "SOLVERS",
        "column": 2,
        "inputs": (
            _sock("garment", "GEOMETRY", n_("Garment"), multi=True),
            _sock("collider", "GEOMETRY", n_("Collider"), multi=True),
            _sock("hair", "GEOMETRY", n_("Hair"), multi=True),
            _sock("seams", "SEAM", n_("Tailor & Seams"), multi=True),
            _sock("airflow", "FIELD", n_("Airflow")),
        ),
        "outputs": (_sock("result", "RESULT", n_("Solve Result")), _sock("garment_out", "GEOMETRY", n_("Solved Garment"))),
        "defaults": {
            "frames": 24, "start_frame": 1, "bake_mode": "SHAPE_KEYS",
            "contact_gap_mm": 1.0, "solver_mode": "IPC_EXACT", "remove_loose_edges": False,
        },
    },
    "ADAPTIVE_REFINE": {
        "label": n_("Adaptive IPC Refine"),
        "category": "SOLVERS",
        "column": 3,
        "inputs": (_sock("result", "RESULT", n_("Solve Result")), _sock("garment", "GEOMETRY", n_("Garment"))),
        "outputs": (_sock("result", "RESULT", n_("Refined Result")), _sock("garment_out", "GEOMETRY", n_("Refined Garment"))),
        "defaults": {"target_object": "", "passes": 2, "max_increase": 2.5, "contact_gap_mm": 1.0, "thickness_mm": 0.5},
    },
    "FINISHED_VIEW": {
        "label": n_("Finished View"),
        "category": "OUTPUTS",
        "column": 4,
        "inputs": (_sock("garment", "GEOMETRY", n_("Garment")),),
        "outputs": (_sock("result", "RESULT", n_("Presentation")),),
        "defaults": {
            "target_object": "", "smoothness": 1, "thickness_mm": 2.0, "plies": 1, "seam_lines": True,
            "seam_groove_mm": 0.8, "piping_mm": 0.0, "stitch_dents": 0.5, "handmade": 0.0,
            "lining_material": "", "edge_material": "",
        },
    },
    "FLOW_VIEW_OUTPUT": {
        "label": n_("Flow View Output"),
        "category": "OUTPUTS",
        "column": 4,
        "inputs": (_sock("airflow", "FIELD", n_("Airflow")), _sock("result", "RESULT", n_("Solve Result"))),
        "outputs": (_sock("result", "RESULT", n_("Flow View")),),
        "defaults": {"mode": "STREAMLINES", "slice_axis": "Y", "slice_fraction": 0.5, "keep_for_render": False, "cache_path": ""},
    },
    "QUALITY_CHECK": {
        "label": n_("Quality & Fit Gate"),
        "category": "OUTPUTS",
        "column": 4,
        "inputs": (_sock("result", "RESULT", n_("Solve Result")), _sock("garment", "GEOMETRY", n_("Garment")), _sock("body", "GEOMETRY", n_("Body"))),
        "outputs": (_sock("result", "RESULT", n_("Certified")),),
        "defaults": {"check_fit_slide": True, "max_crossings": 0, "max_penetrations": 0, "body_object": ""},
    },
}

NODE_CATEGORY_ORDER = (
    ("INPUTS", n_("Inputs")),
    ("TAILOR", n_("Tailor Craft")),
    ("AIRFLOW", n_("Airflow")),
    ("SOLVERS", n_("IPC Solvers")),
    ("OUTPUTS", n_("Outputs & QA")),
)

UPSTREAM_SOLVER_TYPES = frozenset({"COUPLED_IPC_SOLVE", "ADAPTIVE_REFINE"})

# Strict per-node parameter schema constraints checked by validate_pipeline_ir before persistence or planning.
# Tuple formats: ("str",), ("bool",), ("int", lo, hi), ("float", lo, hi), ("enum", choices), ("vec3", lo, hi), ("list",).
PARAM_CONSTRAINTS = {
    "GARMENT_INPUT": {
        "object": ("str",), "fabric_preset": ("str",), "thickness_mm": ("float", 0.05, 50.0), "pin_group": ("str",),
    },
    "BODY_COLLIDER": {
        "object": ("str",), "friction": ("float", 0.0, 2.0), "contact_gap_mm": ("float", 0.05, 25.0),
    },
    "HAIR_GROOM": {
        "object": ("str",), "stiffness": ("float", 0.01, 100.0), "drag_coeff": ("float", 0.0, 10.0),
    },
    "SEAM_PAIR": {
        "seam_id": ("str",), "kind": ("enum", ("SEAM", "STITCH", "ZIPPER", "BUTTONS", "FOLD")),
        "pair_count": ("int", 0, 1000000), "rest_length_m": ("float", 0.0, 10.0),
    },
    "SEAM_ALLOWANCE": {
        "target_object": ("str",), "seam_id": ("str",), "allowance_mode": ("enum", SEAM_ALLOWANCE_MODES),
        "allowance_width_mm": ("float", 2.0, 45.0), "allowance_side": ("enum", SEAM_ALLOWANCE_SIDES),
        "seam_fold_deg": ("float", -180.0, 180.0), "fold_direction": ("enum", SEAM_FOLD_DIRECTIONS),
        "fold_stiffness_mult": ("float", 0.5, 40.0),
    },
    "TOPSTITCH": {
        "topstitch_id": ("str",), "preset": ("str",), "stretch_nm": ("float", 0.0, 1e6), "bend_multiplier": ("float", 0.1, 20.0),
    },
    "TRIM_TACK": {
        "tack_id": ("str",), "kind": ("enum", TRIM_TACK_KINDS), "mass_g": ("float", 0.0, 500.0),
        "tack_object": ("str",), "anchor_tri": ("int", 0, 10000000),
    },
    "WAIST_HOLD": {
        "body_object": ("str",), "pin_group": ("str",),
        "hold_stiffness": ("float", 1.0, 1e6), "hold_damping": ("float", 0.0, 10.0),
    },
    "AIR_NOZZLE": {
        "id": ("str",), "shape": ("enum", NOZZLE_SHAPES), "object": ("str",), "position": ("vec3", -1000.0, 1000.0),
        "direction": ("vec3", -10.0, 10.0), "velocity_mps": ("vec3", -100.0, 100.0),
        "velocity_space": ("enum", VELOCITY_SPACES), "radius_m": ("float", 0.005, 10.0),
        "length_m": ("float", 0.01, 20.0), "slot_height_m": ("float", 0.002, 10.0),
        "spread_rad": ("float", 0.0, 1.35), "strength": ("float", 0.0, 1.0),
        "swirl_rad_s": ("float", -200.0, 200.0), "falloff": ("float", 0.0, 1.0),
        "follow_transform": ("bool",), "inherit_motion": ("bool",), "active": ("bool",),
        "start_frame": ("int", -1000000, 1000000), "end_frame": ("int", -1000000, 1000000),
    },
    "FIELD_EXPR": {
        "parameter": ("enum", RECIPE_TARGET_PARAMS), "curve_preset": ("enum", ("STEADY", "PULSE", "RAMP_UP", "GUST")),
        "output_node": ("str",), "nodes": ("list",),
    },
    "AIR_DOMAIN": {
        "enabled": ("bool",), "preset": ("enum", AIRFLOW_PRESETS), "backend": ("enum", AIRFLOW_BACKENDS),
        "cell_size_m": ("float", 0.005, 0.5), "max_cells": ("int", 512, 2097152),
        "air_density": ("float", 0.05, 20.0), "ambient_wind": ("vec3", -80.0, 80.0),
        "vorticity": ("float", 0.0, 5.0), "viscosity": ("float", 0.0, 0.1),
        "cloth_permeability": ("float", 0.0, 1.0), "cloth_drag_coeff": ("float", 0.0, 10.0),
        "hair_drag_coeff": ("float", 0.0, 10.0), "hair_sheltering": ("float", 0.0, 1.0),
        "two_way": ("bool",), "use_bfecc": ("bool",), "substeps": ("int", 1, 128),
        "pressure_iters": ("int", 8, 120), "domain_padding_m": ("float", 0.0, 5.0),
        "domain_bounds": ("list",), "buoyancy": ("float", -50.0, 50.0), "cache_path": ("str",),
        "flow_view_mode": ("enum", FLOW_VIEW_MODES), "slice_axis": ("enum", SLICE_AXES),
        "slice_fraction": ("float", 0.0, 1.0), "streamline_count": ("int", 4, 256),
        "tracer_count": ("int", 8, 1024), "verify_recipe_digest": ("bool",),
        "strict_frame": ("bool",), "keep_for_render": ("bool",),
    },
    "COUPLED_IPC_SOLVE": {
        "frames": ("int", 1, 240), "start_frame": ("int", 1, 100000),
        "bake_mode": ("enum", ("APPLY_FRAME", "SHAPE_KEYS", "MODIFIER_CACHE", "POINT_CACHE_PC2")),
        "contact_gap_mm": ("float", 0.05, 25.0), "solver_mode": ("enum", ("AUTO", "IPC_EXACT", "FAST_XPBD")),
        "remove_loose_edges": ("bool",),
    },
    "ADAPTIVE_REFINE": {
        "target_object": ("str",), "passes": ("int", 1, 4), "max_increase": ("float", 1.0, 8.0),
        "contact_gap_mm": ("float", 0.05, 25.0), "thickness_mm": ("float", 0.05, 50.0),
    },
    "FINISHED_VIEW": {
        "target_object": ("str",), "smoothness": ("int", 0, 3), "thickness_mm": ("float", 0.0, 15.0), "plies": ("int", 1, 4),
        "seam_lines": ("bool",), "seam_groove_mm": ("float", 0.0, 4.0), "piping_mm": ("float", 0.0, 6.0),
        "stitch_dents": ("float", 0.0, 1.0), "handmade": ("float", 0.0, 1.0),
        "lining_material": ("str",), "edge_material": ("str",),
    },
    "FLOW_VIEW_OUTPUT": {
        "mode": ("enum", FLOW_VIEW_MODES), "slice_axis": ("enum", SLICE_AXES),
        "slice_fraction": ("float", 0.0, 1.0), "keep_for_render": ("bool",), "cache_path": ("str",),
    },
    "QUALITY_CHECK": {
        "check_fit_slide": ("bool",), "max_crossings": ("int", 0, 100000),
        "max_penetrations": ("int", 0, 100000), "body_object": ("str",),
    },
}


def get_node_socket_spec(node_type, direction, sock_name):
    """Look up socket spec dict by `(node_type, 'inputs'|'outputs', sock_name)`."""
    spec = NODE_CATALOG.get(str(node_type))
    if not spec:
        return None
    for s in spec.get(direction, ()):
        if s["name"] == sock_name:
            return s
    return None
