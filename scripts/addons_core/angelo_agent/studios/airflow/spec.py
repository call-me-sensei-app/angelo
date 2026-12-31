# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, presets & schemas for Two-Way Coupled Airflow, Flow View & Declarative Recipes (NO_NUMPY_OK)."""

from types import MappingProxyType

from ...action_schema_types import (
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
from ...ui_text import n_

AIRFLOW_RECIPE_PROP = "angelo_airflow_recipe_v1"
AIRFLOW_CACHE_PROP = "angelo_airflow_cache_v1"
FLOW_VIEW_OBJ_PREFIX = "Angelo_FlowView_"

AIRFLOW_OPERATIONS = (
    "SIMULATE",
    "CONFIGURE",
    "DOMAIN_PREVIEW",
    "INSPECT_FLOW",
    "INSPECT_RECIPE",
    "BAKE_FLOW_VIEW",
    "CLEAR_FLOW_VIEW",
    "INSPECT_PIPELINE",
    "VALIDATE_PIPELINE",
    "PATCH_PIPELINE",
    "PLAN_SIMULATION",
    "INSPECT_RESULT",
    "COMPARE_RESULTS",
    "RESTORE_RESULT",
)

PIPELINE_OPERATIONS = frozenset({
    "INSPECT_PIPELINE",
    "VALIDATE_PIPELINE",
    "PATCH_PIPELINE",
    "PLAN_SIMULATION",
    "INSPECT_RESULT",
    "COMPARE_RESULTS",
    "RESTORE_RESULT",
})

AIRFLOW_PRESETS = (
    "CUSTOM",
    "GENTLE_BREEZE",
    "HAIR_DRYER",
    "SPINNING_FAN",
    "WIND_TUNNEL",
    "WAKE_BLAST",
)

AIRFLOW_PRESET_CHOICES = (
    ("CUSTOM", n_("Custom")),
    ("GENTLE_BREEZE", n_("Gentle Breeze")),
    ("HAIR_DRYER", n_("Hair Dryer Jet")),
    ("SPINNING_FAN", n_("Spinning Fan")),
    ("WIND_TUNNEL", n_("Wind Tunnel")),
    ("WAKE_BLAST", n_("Wake Blast")),
)

NOZZLE_CURVE_PRESET_CHOICES = (
    ("STEADY", n_("Steady")),
    ("PULSE", n_("Pulse")),
    ("RAMP_UP", n_("Ramp Up")),
    ("GUST", n_("Gust")),
)
AIRFLOW_CURVE_PRESET_CHOICES = NOZZLE_CURVE_PRESET_CHOICES

NOZZLE_SHAPES = ("CONE", "DISK", "SLOT", "MESH")
VELOCITY_SPACES = ("WORLD", "LOCAL")

FLOW_VIEW_MODES = (
    "OFF",
    "DOMAIN_PREVIEW",
    "CELLS",
    "STREAMLINES",
    "SLICE_SPEED",
    "SLICE_ARROWS",
    "SLICE_PRESSURE",
    "TRACERS",
)

FLOW_VIEW_MODE_CHOICES = (
    ("OFF", n_("Off")),
    ("DOMAIN_PREVIEW", n_("Domain Box")),
    ("STREAMLINES", n_("Streamlines")),
    ("SLICE_SPEED", n_("Speed Slice")),
    ("SLICE_ARROWS", n_("Arrow Slice")),
    ("SLICE_PRESSURE", n_("Pressure Slice")),
    ("TRACERS", n_("Tracers")),
    ("CELLS", n_("Grid Cells")),
)

SLICE_AXES = ("X", "Y", "Z")
AIRFLOW_BACKENDS = ("AUTO", "METAL", "CUDA", "HIP", "ONEAPI", "CPU")

# Bounded declarative physics recipe AST node operations (zero eval / Python callbacks).
RECIPE_NODE_OPS = (
    "CONSTANT",
    "FRAME",
    "ATTRIBUTE",
    "CURVE",
    "ADD",
    "MULTIPLY",
    "CLAMP",
    "REMAP",
    "MIX",
    "SMOOTHSTEP",
)

RECIPE_TARGET_PARAMS = (
    "wind_speed",
    "wind_vec",
    "air_density",
    "vorticity",
    "nozzle_strength",
)

MAX_RECIPE_NODES = 32
MAX_AIRFLOW_AXIS = 160
MAX_AIRFLOW_CELLS = 2097152  # 128^3
DEFAULT_CELL_SIZE_M = 0.04

AIRFLOW_PRESET_SPECS = MappingProxyType({
    "CUSTOM": MappingProxyType({
        "cell_size_m": 0.04, "air_density": 1.225, "ambient_wind": (0.0, 0.0, 0.0),
        "vorticity": 0.35, "cloth_permeability": 0.05, "two_way": True,
        "substeps": 2, "pressure_iters": 28,
    }),
    "GENTLE_BREEZE": MappingProxyType({
        "cell_size_m": 0.045, "air_density": 1.225, "ambient_wind": (2.5, 0.0, 0.0),
        "vorticity": 0.30, "cloth_permeability": 0.08, "two_way": True,
        "substeps": 2, "pressure_iters": 24,
    }),
    "HAIR_DRYER": MappingProxyType({
        "cell_size_m": 0.025, "air_density": 1.15, "ambient_wind": (0.0, 0.0, 0.0),
        "vorticity": 0.55, "cloth_permeability": 0.02, "two_way": True,
        "substeps": 3, "pressure_iters": 32,
        "default_nozzle": {
            "shape": "CONE", "velocity_mps": [0.0, 0.0, 12.0], "velocity_space": "LOCAL",
            "radius_m": 0.035, "length_m": 0.45, "spread_rad": 0.22, "strength": 0.90,
        },
    }),
    "SPINNING_FAN": MappingProxyType({
        "cell_size_m": 0.035, "air_density": 1.225, "ambient_wind": (0.0, 0.0, 0.0),
        "vorticity": 0.65, "cloth_permeability": 0.04, "two_way": True,
        "substeps": 2, "pressure_iters": 32,
        "default_nozzle": {
            "shape": "DISK", "velocity_mps": [0.0, 0.0, 7.5], "velocity_space": "LOCAL",
            "radius_m": 0.22, "length_m": 0.14, "strength": 0.88, "swirl_rad_s": 8.0,
        },
    }),
    "WIND_TUNNEL": MappingProxyType({
        "cell_size_m": 0.035, "air_density": 1.225, "ambient_wind": (8.0, 0.0, 0.0),
        "vorticity": 0.40, "cloth_permeability": 0.03, "two_way": True,
        "substeps": 2, "pressure_iters": 36,
    }),
    "WAKE_BLAST": MappingProxyType({
        "cell_size_m": 0.03, "air_density": 1.225, "ambient_wind": (0.0, 0.0, 0.0),
        "vorticity": 0.75, "cloth_permeability": 0.02, "two_way": True,
        "substeps": 3, "pressure_iters": 36,
    }),
})

AIRFLOW_NOZZLE_SCHEMA = stated(obj({
    "id": text(48),
    "shape": enum(NOZZLE_SHAPES, "CONE"),
    "object": NULLABLE_POINTER,
    "position": nullable(array(number(-1000.0, 1000.0), 3, 3)),
    "direction": nullable(array(number(-10.0, 10.0), 3, 3)),
    "velocity_mps": array(number(-100.0, 100.0), 3, 3, [0.0, 0.0, 8.0]),
    "velocity_space": enum(VELOCITY_SPACES, "LOCAL"),
    "follow_transform": boolean(True),
    "inherit_motion": boolean(False),
    "active": boolean(True),
    "start_frame": integer(1, 100000),
    "end_frame": integer(1, 100000),
    "radius_m": number(0.005, 10.0, 0.08),
    "length_m": number(0.01, 20.0, 0.45),
    "slot_height_m": number(0.005, 10.0, 0.04),
    "spread_rad": number(0.0, 1.35, 0.2),
    "strength": number(0.0, 1.0, 0.88),
    "falloff": number(0.0, 1.0, 0.25),
    "swirl_rad_s": number(-200.0, 200.0, 0.0),
}, required=()), keep=(
    "shape", "object", "position", "direction", "velocity_mps", "velocity_space",
    "follow_transform", "inherit_motion", "radius_m", "length_m", "slot_height_m",
    "spread_rad", "strength", "falloff", "swirl_rad_s",
))

RECIPE_EXPR_NODE_SCHEMA = stated(obj({
    "id": text(32),
    "op": enum(RECIPE_NODE_OPS, "CONSTANT"),
    "value": number(-1000000, 1000000),
    "vec": array(number(-1000000, 1000000), 3, 3),
    "attribute": text(64),
    "default": number(-1000000, 1000000),
    "inputs": array(text(32), 0, 4),
    "min_val": number(-1000000, 1000000),
    "max_val": number(-1000000, 1000000),
    "in_min": number(-1000000, 1000000),
    "in_max": number(-1000000, 1000000),
    "out_min": number(-1000000, 1000000),
    "out_max": number(-1000000, 1000000),
    "points": array(array(number(-1000000, 1000000), 2, 2), 0, 16),
}, required=("id", "op")))

RECIPE_BINDING_SCHEMA = obj({
    "parameter": enum(RECIPE_TARGET_PARAMS, "wind_speed"),
    "output_node": text(32),
    "nodes": array(RECIPE_EXPR_NODE_SCHEMA, 1, MAX_RECIPE_NODES, []),
}, required=("parameter", "output_node", "nodes"))

_AIRFLOW_SOLVER_FIELDS = {
    "enabled": boolean(True),
    "preset": enum(AIRFLOW_PRESETS, "CUSTOM"),
    "cell_size_m": nullable(number(0.005, 0.5)),
    "max_cells": integer(512, MAX_AIRFLOW_CELLS, 262144),
    "air_density": nullable(number(0.05, 10.0)),
    "ambient_wind": nullable(array(number(-80.0, 80.0), 3, 3)),
    "vorticity": nullable(number(0.0, 3.0)),
    "viscosity": number(0.0, 0.05, 1.5e-5),
    "cloth_permeability": nullable(number(0.0, 1.0)),
    "cloth_drag_coeff": number(0.1, 4.0, 1.2),
    "hair_drag_coeff": number(0.2, 4.0, 1.1),
    "hair_sheltering": number(0.0, 1.0, 0.45),
    "two_way": nullable(boolean(True)),
    "use_bfecc": boolean(True),
    "substeps": nullable(integer(1, 64)),
    "pressure_iters": nullable(integer(8, 120)),
    "domain_padding_m": number(0.05, 5.0, 0.35),
    "domain_bounds": nullable(array(number(-1000.0, 1000.0), 6, 6)),
    "backend": enum(AIRFLOW_BACKENDS, "AUTO"),
    "nozzles": array(AIRFLOW_NOZZLE_SCHEMA, 0, 16, []),
    "cache_path": nullable(text(512)),
    "recipes": array(RECIPE_BINDING_SCHEMA, 0, 8, []),
}

AIRFLOW_SOLVER_CONFIG_SCHEMA = obj(_AIRFLOW_SOLVER_FIELDS, required=())
AIRFLOW_CLOTH_SOLVER_SCHEMA = obj(
    {k: v for k, v in _AIRFLOW_SOLVER_FIELDS.items() if k not in ("hair_drag_coeff", "hair_sheltering")}, required=(),
)
AIRFLOW_HAIR_SOLVER_SCHEMA = obj(
    {k: v for k, v in _AIRFLOW_SOLVER_FIELDS.items() if k not in ("cloth_permeability", "cloth_drag_coeff")}, required=(),
)

AIRFLOW_CONFIG_SCHEMA = obj({
    **_AIRFLOW_SOLVER_FIELDS,
    "flow_view_mode": enum(FLOW_VIEW_MODES, "OFF"),
    "slice_axis": enum(SLICE_AXES, "Y"),
    "slice_fraction": number(0.0, 1.0, 0.5),
    "streamline_count": integer(4, 256, 36),
    "tracer_count": integer(8, 1024, 96),
    "verify_recipe_digest": boolean(False),
    "strict_frame": boolean(False),
    "keep_for_render": boolean(False),
}, required=())


def resolve_airflow_settings(cfg):
    """Merge preset defaults with explicit overrides cleanly (NO_NUMPY_OK)."""
    raw = dict(cfg or {})
    preset_key = str(raw.get("preset") or "CUSTOM").upper()
    if preset_key not in AIRFLOW_PRESET_SPECS:
        preset_key = "CUSTOM"
    base = dict(AIRFLOW_PRESET_SPECS[preset_key])
    out = {
        "enabled": bool(raw.get("enabled", True)),
        "preset": preset_key,
        "cell_size_m": float(raw["cell_size_m"]) if raw.get("cell_size_m") is not None else float(base["cell_size_m"]),
        "max_cells": int(raw.get("max_cells", 262144)),
        "air_density": float(raw["air_density"]) if raw.get("air_density") is not None else float(base["air_density"]),
        "ambient_wind": tuple(
            float(v) for v in (raw["ambient_wind"] if raw.get("ambient_wind") is not None else base["ambient_wind"])
        ),
        "vorticity": float(raw["vorticity"]) if raw.get("vorticity") is not None else float(base["vorticity"]),
        "viscosity": float(raw.get("viscosity", 1.5e-5)),
        "cloth_permeability": float(
            raw["cloth_permeability"] if raw.get("cloth_permeability") is not None else base["cloth_permeability"]
        ),
        "cloth_drag_coeff": float(raw.get("cloth_drag_coeff", 1.2)),
        "hair_drag_coeff": float(raw.get("hair_drag_coeff", 1.1)),
        "hair_sheltering": float(raw.get("hair_sheltering", 0.45)),
        "two_way": bool(raw["two_way"]) if raw.get("two_way") is not None else bool(base["two_way"]),
        "use_bfecc": bool(raw.get("use_bfecc", True)),
        "substeps": int(raw["substeps"]) if raw.get("substeps") is not None else int(base["substeps"]),
        "pressure_iters": int(
            raw["pressure_iters"] if raw.get("pressure_iters") is not None else base["pressure_iters"]
        ),
        "domain_padding_m": float(raw.get("domain_padding_m", 0.35)),
        "domain_bounds": list(raw["domain_bounds"]) if raw.get("domain_bounds") is not None else None,
        "backend": str(raw.get("backend") or "AUTO").upper(),
        "nozzles": list(raw.get("nozzles") or ()),
        "cache_path": (str(raw["cache_path"]).strip() or None) if raw.get("cache_path") else None,
        "flow_view_mode": str(raw.get("flow_view_mode") or "OFF").upper(),
        "slice_axis": str(raw.get("slice_axis") or "Y").upper(),
        "slice_fraction": float(raw.get("slice_fraction", 0.5)),
        "streamline_count": int(raw.get("streamline_count", 36)),
        "tracer_count": int(raw.get("tracer_count", 96)),
        "verify_recipe_digest": bool(raw.get("verify_recipe_digest", False)),
        "strict_frame": bool(raw.get("strict_frame", False)),
        "keep_for_render": bool(raw.get("keep_for_render", False)),
        "recipes": list(raw.get("recipes") or ()),
    }
    no_def = bool(raw.get("_no_default_nozzle", False))
    if not out["nozzles"] and not no_def and "default_nozzle" in base:
        out["nozzles"] = [dict(base["default_nozzle"])]
    if no_def and not out["nozzles"]:
        out["_no_default_nozzle"] = True
    return out


def build_curve_recipe_binding(preset, *, parameter="nozzle_strength"):
    """Compile an artist timing preset (STEADY/PULSE/RAMP_UP/GUST) into a valid AST binding (NO_NUMPY_OK)."""
    key = str(preset or "STEADY").upper()
    pts_map = {
        "STEADY": [[0.0, 1.0], [1.0, 1.0]],
        "PULSE": [[0.0, 0.15], [0.25, 1.0], [0.5, 0.2], [0.75, 1.0], [1.0, 0.15]],
        "RAMP_UP": [[0.0, 0.0], [0.4, 0.6], [1.0, 1.0]],
        "GUST": [[0.0, 0.1], [0.3, 0.35], [0.55, 1.0], [0.75, 0.45], [1.0, 0.15]],
    }
    if key == "STEADY" or key not in pts_map:
        return None
    return {
        "parameter": str(parameter),
        "output_node": "timing_curve",
        "nodes": [
            {"id": "f", "op": "FRAME"},
            {"id": "timing_curve", "op": "CURVE", "inputs": ["f"], "points": pts_map[key]},
        ],
    }


def collect_airflow_references(cfg):
    """Collect scene object references inside an airflow config (NO_NUMPY_OK)."""
    if not isinstance(cfg, dict):
        return []
    refs = []
    for noz in cfg.get("nozzles") or ():
        if isinstance(noz, dict):
            ref = noz.get("object")
            if isinstance(ref, str) and ref.strip():
                refs.append(ref.strip())
    return refs
