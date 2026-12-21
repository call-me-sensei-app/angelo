# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts, blend modes, and smart-material presets for Layered Non-Destructive 3D PBR Painting (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

PBR_CHANNELS = ("BASE_COLOR", "ROUGHNESS", "METALLIC", "HEIGHT", "NORMAL")
PBR_LAYER_TYPES = ("FILL", "PAINT", "PROCEDURAL", "SMART_MATERIAL", "ADJUSTMENT")
PBR_BLEND_MODES = ("MIX", "MULTIPLY", "ADD", "SCREEN", "OVERLAY")
PBR_MASK_SOURCES = ("NONE", "CURVATURE_EDGES", "AO_CAVITY", "THICKNESS", "MATERIAL_ID")
PBR_OPERATIONS = (
    "INIT_STACK",
    "BAKE_SUPPORT_MAPS",
    "ADD_LAYER",
    "UPDATE_LAYER",
    "REMOVE_LAYER",
    "REORDER_LAYER",
    "PAINT_STROKE",
    "PAINT_3D_STROKE",
    "PAINT_MASK_STROKE",
    "APPLY_SMART_MATERIAL",
    "COMPILE_STACK",
)

SMART_MATERIAL_PRESETS = {
    "WORN_STEEL": {
        "base_color": [0.46, 0.49, 0.52, 1.0],
        "edge_color": [0.78, 0.80, 0.83, 1.0],
        "roughness": 0.34,
        "edge_roughness": 0.16,
        "metallic": 0.92,
        "wear_strength": 0.65,
        "dirt_strength": 0.35,
    },
    "STYLIZED_LEATHER": {
        "base_color": [0.28, 0.15, 0.09, 1.0],
        "edge_color": [0.48, 0.30, 0.19, 1.0],
        "roughness": 0.58,
        "edge_roughness": 0.42,
        "metallic": 0.0,
        "wear_strength": 0.55,
        "dirt_strength": 0.45,
    },
    "PAINTED_CERAMIC": {
        "base_color": [0.82, 0.25, 0.22, 1.0],
        "edge_color": [0.90, 0.88, 0.84, 1.0],
        "roughness": 0.22,
        "edge_roughness": 0.65,
        "metallic": 0.0,
        "wear_strength": 0.50,
        "dirt_strength": 0.25,
    },
    "ANIME_FABRIC_WEAVE": {
        "base_color": [0.16, 0.24, 0.46, 1.0],
        "edge_color": [0.28, 0.38, 0.64, 1.0],
        "roughness": 0.78,
        "edge_roughness": 0.68,
        "metallic": 0.0,
        "wear_strength": 0.35,
        "dirt_strength": 0.30,
    },
}

PBR_STACK_PROP = "angelo_pbr_stack_v1"

PBR_PAINT_SCHEMA = obj({
    "operation": enum(PBR_OPERATIONS, "INIT_STACK"),
    "layer_name": nullable(text(64)),
    "layer_type": enum(PBR_LAYER_TYPES, "FILL"),
    "smart_preset": enum(tuple(SMART_MATERIAL_PRESETS.keys()), "WORN_STEEL"),
    "resolution": integer(64, 8192, 256),
    "blend_mode": enum(PBR_BLEND_MODES, "MIX"),
    "opacity": number(0.0, 1.0, 1.0),
    "visible": boolean(True),
    "mask_source": enum(PBR_MASK_SOURCES, "NONE"),
    "mask_threshold": number(0.0, 1.0, 0.52),
    "mask_invert": boolean(False),
    "base_color": array(number(0.0, 1.0), 4, 4, [0.55, 0.55, 0.58, 1.0]),
    "roughness": number(0.0, 1.0, 0.5),
    "metallic": number(0.0, 1.0, 0.0),
    "height_offset": number(-1.0, 1.0, 0.0),
    "uv_point": array(number(0.0, 10.0), 2, 2, [0.5, 0.5]),
    "stroke_points_3d": array(array(number(-1e4, 1e4), 3, 3), 0, 256, []),
    "stroke_pressures": array(number(0.0, 1.0), 0, 256, []),
    "stroke_tilts": array(array(number(-1.0, 1.0), 2, 2), 0, 256, []),
    "pressure_gamma": number(0.15, 6.0, 1.0),
    "tilt_gamma": number(0.15, 6.0, 1.0),
    "tilt_aspect_strength": number(0.0, 2.0, 0.65),
    "brush_radius": number(0.005, 0.5, 0.08),
    "brush_hardness": number(0.0, 0.99, 0.55),
    "brush_flow": number(0.05, 1.0, 0.85),
    "mirror_x": boolean(False),
    "to_index": nullable(integer(0, 128)),
    "material_id_color": array(number(0.0, 1.0), 4, 4, [1.0, 1.0, 1.0, 1.0]),
}, required=("operation",))

PBR_PAINT_SCHEMAS = {"pbr_paint_layer": PBR_PAINT_SCHEMA}
PBR_PAINT_MUTATIONS = {"pbr_paint_layer": ("object", "materials", "images", "mesh")}
PBR_PAINT_NOTES = {
    "pbr_paint_layer": (
        "pbr_paint_layer: manages non-destructive multi-channel 3D PBR texture paint stacks "
        "(Base Color, Roughness, Metallic, Height, Normal) wired to baked Curvature/AO/Thickness/"
        "Material-ID support maps and Material Presets."
    ),
}


def default_pbr_stack(resolution=256):
    return {
        "version": 1,
        "resolution": int(resolution),
        "support_maps": {},
        "layers": [],
    }


def pbr_paint_spec_rules():
    def _canon(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"UPDATE_LAYER", "REMOVE_LAYER", "REORDER_LAYER"} and not p.get("layer_name"):
            raise ValueError(f"pbr_paint_layer operation {p['operation']} requires layer_name")
        if p["operation"] == "REORDER_LAYER" and p.get("to_index") is None:
            raise ValueError("pbr_paint_layer REORDER_LAYER requires to_index")
    return {"pbr_paint_layer": _canon}
