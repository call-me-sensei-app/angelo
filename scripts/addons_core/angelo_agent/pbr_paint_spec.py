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
from .studios.pbr_paint_v2.brush_spec import (
    BRUSH_OVERRIDE_SCHEMA,
    MAX_STROKE_DABS,
    RADIUS_SPACES,
    estimate_dab_count,
    resolve_brush_config,
)
from .studios.pbr_paint_v2.presets import (
    ALPHA_STENCILS,
    PBR_BLEND_MODES_V2,
    PROCEDURAL_PATTERNS,
    SMART_MASK_SOURCES_V2,
    SMART_MATERIAL_PRESETS_V2,
)

PBR_CHANNELS = ("BASE_COLOR", "ROUGHNESS", "METALLIC", "HEIGHT", "NORMAL")
PBR_PAINT_CHANNELS = ("ALL", "COLOR", "RMH")
PBR_LAYER_TYPES = ("FILL", "PAINT", "PROCEDURAL", "SMART_MATERIAL", "ADJUSTMENT")
PBR_BLEND_MODES = PBR_BLEND_MODES_V2
PBR_MASK_SOURCES = SMART_MASK_SOURCES_V2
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
    "ERASE_STROKE",
    "IMPORT_BRUSHES",
    "LIST_BRUSHES",
    "SAVE_BRUSH_PRESET",
    "DELETE_BRUSH_PRESET",
    "APPLY_SMART_MATERIAL",
    "COMPILE_STACK",
)

SMART_MATERIAL_PRESETS = SMART_MATERIAL_PRESETS_V2

PBR_STACK_PROP = "angelo_pbr_stack_v1"

PBR_PAINT_SCHEMA = obj({
    "operation": enum(PBR_OPERATIONS, "INIT_STACK"),
    "layer_name": nullable(text(64)),
    "layer_type": enum(PBR_LAYER_TYPES, "FILL"),
    "smart_preset": enum(tuple(SMART_MATERIAL_PRESETS.keys()), "WORN_STEEL"),
    "resolution": nullable(integer(64, 8192)),
    "blend_mode": enum(PBR_BLEND_MODES, "MIX"),
    "opacity": nullable(number(0.0, 1.0)),
    "visible": boolean(True),
    "mask_source": enum(PBR_MASK_SOURCES, "NONE"),
    "mask_threshold": number(0.0, 1.0, 0.52),
    "mask_contrast": number(0.1, 8.0, 1.5),
    "mask_invert": boolean(False),
    "mask_value": nullable(number(0.0, 1.0)),
    "channels": enum(PBR_PAINT_CHANNELS, "ALL"),
    "height_blend_contrast": number(0.01, 1.0, 0.15),
    "triplanar": boolean(False),
    "procedural_pattern": enum(PROCEDURAL_PATTERNS, "PERLIN_FBM"),
    "procedural_scale": number(0.5, 64.0, 6.0),
    "stencil": enum(ALPHA_STENCILS, "ROUND_SOFT"),
    "brush_preset": nullable(text(64)),
    "brush": BRUSH_OVERRIDE_SCHEMA,
    "seed": nullable(integer(0, 2**31 - 1)),
    "radius_space": enum(RADIUS_SPACES, "UV"),
    "base_color": array(number(0.0, 1.0), 4, 4, [0.55, 0.55, 0.58, 1.0]),
    "roughness": number(0.0, 1.0, 0.5),
    "metallic": number(0.0, 1.0, 0.0),
    "height_offset": number(-1.0, 1.0, 0.0),
    "uv_point": array(number(0.0, 10.0), 2, 2, [0.5, 0.5]),
    "uv_points": array(array(number(0.0, 10.0), 2, 2), 0, 256, []),
    "stroke_points_3d": array(array(number(-1e4, 1e4), 3, 3), 0, 256, []),
    "stroke_pressures": array(number(0.0, 1.0), 0, 256, []),
    "stroke_tilts": array(array(number(-1.0, 1.0), 2, 2), 0, 256, []),
    "pressure_gamma": number(0.15, 6.0, 1.0),
    "tilt_gamma": number(0.15, 6.0, 1.0),
    "tilt_aspect_strength": number(0.0, 2.0, 0.65),
    "brush_radius": number(0.005, 0.5, 0.08),
    "brush_hardness": nullable(number(0.0, 0.99)),
    "brush_flow": nullable(number(0.01, 1.0)),
    "mirror_x": boolean(False),
    "to_index": nullable(integer(0, 128)),
    "material_id_color": array(number(0.0, 1.0), 4, 4, [1.0, 1.0, 1.0, 1.0]),
    "filepath": nullable(text(512)),
    "preset_name": nullable(text(64)),
    "sync_blender_brushes": boolean(False),
    "page_offset": integer(0, 10000, 0),
    "page_limit": integer(1, 200, 50),
}, required=("operation",))

PBR_PAINT_SCHEMAS = {"pbr_paint_layer": PBR_PAINT_SCHEMA}
PBR_PAINT_MUTATIONS = {"pbr_paint_layer": ("object", "materials", "images", "mesh")}
PBR_PAINT_NOTES = {
    "pbr_paint_layer": (
        "pbr_paint_layer: non-destructive multi-channel 3D PBR paint stacks (Base Color, Roughness, Metallic, "
        "Height, Normal), Smart Materials, and painterly brush engine (PAINT_3D_STROKE, PAINT_STROKE, "
        "PAINT_MASK_STROKE, ERASE_STROKE, IMPORT_BRUSHES, LIST_BRUSHES, SAVE_BRUSH_PRESET, DELETE_BRUSH_PRESET; "
        "brush_preset + sparse brush overrides for Shape, Scatter, Dual Brush, Transfer, Color/PBR, Wet Edges & .abr)."
    ),
}

_STROKE_OPS = frozenset({"PAINT_STROKE", "PAINT_3D_STROKE", "PAINT_MASK_STROKE", "ERASE_STROKE"})


def default_pbr_stack(resolution=256):
    return {
        "version": 1,
        "resolution": int(resolution),
        "support_maps": {},
        "layers": [],
    }


def pbr_paint_spec_rules():
    def _canon(result, raw):
        p = result["parameters"]
        raw_p = (raw.get("parameters") or {}) if isinstance(raw, dict) else {}
        op = p["operation"]
        if op in {"UPDATE_LAYER", "REMOVE_LAYER", "REORDER_LAYER"} and not p.get("layer_name"):
            raise ValueError(f"pbr_paint_layer operation {op} requires layer_name")
        if op == "REORDER_LAYER" and p.get("to_index") is None:
            raise ValueError("pbr_paint_layer REORDER_LAYER requires to_index")
        if op == "IMPORT_BRUSHES" and not str(p.get("filepath") or "").strip():
            raise ValueError("pbr_paint_layer IMPORT_BRUSHES requires filepath (.abr, .png/.tif/.exr, .zip, or directory)")
        if op in {"SAVE_BRUSH_PRESET", "DELETE_BRUSH_PRESET"} and not str(p.get("preset_name") or "").strip():
            raise ValueError(f"pbr_paint_layer {op} requires preset_name")
        if op == "PAINT_3D_STROKE" and not (p.get("stroke_points_3d") or ()):
            raise ValueError(
                "pbr_paint_layer PAINT_3D_STROKE requires non-empty stroke_points_3d "
                "(use PAINT_STROKE for UV-space uv_point/uv_points painting)"
            )
        if op in _STROKE_OPS:
            pts = p.get("stroke_points_3d") or ()
            uv_pts = p.get("uv_points") or ()
            prs = p.get("stroke_pressures") or ()
            tlt = p.get("stroke_tilts") or ()
            ref_len = len(pts) if pts else len(uv_pts)
            if prs and ref_len > 0 and len(prs) != ref_len:
                raise ValueError(f"stroke_pressures length ({len(prs)}) must match stroke points ({ref_len})")
            if tlt and ref_len > 0 and len(tlt) != ref_len:
                raise ValueError(f"stroke_tilts length ({len(tlt)}) must match stroke points ({ref_len})")
            flat = {"_raw_stencil": raw_p.get("stencil"), "stencil": p.get("stencil")}
            if p.get("brush_hardness") is not None:
                flat["brush_hardness"] = p["brush_hardness"]
            if p.get("brush_flow") is not None:
                flat["brush_flow"] = p["brush_flow"]
            if p.get("opacity") is not None:
                flat["opacity"] = p["opacity"]
            cfg, _h, _f, _o = resolve_brush_config(
                p.get("brush_preset"), p.get("brush"), flat,
                strict=True, allow_scene_prefixes=True,
            )
            est = estimate_dab_count(
                pts, cfg, p.get("brush_radius", 0.08),
                mirror_x=bool(p.get("mirror_x", False)),
                uv_points=uv_pts,
            )
            if est > MAX_STROKE_DABS:
                raise ValueError(
                    f"Estimated stroke dab count ({est}) exceeds maximum ({MAX_STROKE_DABS}); "
                    "increase brush.tip.spacing, increase brush_radius, or split stroke_points_3d into shorter strokes"
                )
    return {"pbr_paint_layer": _canon}
