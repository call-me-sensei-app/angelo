# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema, presets & constants for Angelo v4.0.0 3D Painterly Brushstroke Studio (NO_NUMPY_OK)."""

from __future__ import annotations

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

PAINTERLY_STUDIO_TAG = "painterly_studio"
PAINTERLY_STATE_PROP = "angelo_painterly_state_v1"
PAINTERLY_SHELL_PROP = "angelo_painterly_shell_v1"
PAINTERLY_WATER_PROP = "angelo_painterly_water_v1"
PAINTERLY_TOD_PROP = "angelo_painterly_tod"
PAINTERLY_SKIN_MOD_NAME = "AngeloPainterlySkin"
PAINTERLY_WATER_MOD_NAME = "AngeloPainterlyWaterPrep"
PAINTERLY_PAPER_EFFECT_NAME = "Angelo Painterly Paper"
PAINTERLY_ATLAS_IMAGE_NAME = "Angelo_Painterly_BrushAtlas"
PAINTERLY_ENV_GROUP_NAME = "AngeloPainterlyEnv"
PAINTERLY_BRUSH_MAT_PREFIX = "AngeloPainterlyBrush"
PAINTERLY_UNDERPAINT_MAT_PREFIX = "AngeloPainterlyUnderpaint"
PAINTERLY_WATER_MAT_PREFIX = "AngeloPainterlyWater"
PAINTERLY_SUN_NAME = "Angelo_Painterly_Sun"
PAINTERLY_OCCLUDERS_NAME = "Angelo_Painterly_Occluders"

PAINTERLY_OPS = (
    "INSPECT",
    "ESTIMATE",
    "APPLY_LOOK",
    "PAINT_PASSES",
    "SET_FLOW",
    "PAINT_WATER",
    "RELIGHT",
    "SET_PAPER",
    "REBIND",
    "BAKE_EXPORT",
    "REMOVE",
)

PAINTERLY_STYLES = (
    "WATERCOLOR",
    "GOUACHE",
    "OIL_IMPASTO",
    "DRY_BRUSH",
    "INK_WASH",
)

PAINTERLY_PASSES = (
    "BASE",
    "FILL",
    "LICHEN",
    "MOSS",
    "DABS",
    "FLECKS",
    "FOLIAGE",
    "WATER",
)

PASS_TO_ID = {
    "UNDERPAINT": -1,
    "BASE": 0,
    "FILL": 1,
    "LICHEN": 2,
    "MOSS": 3,
    "DABS": 4,
    "FLECKS": 5,
    "FOLIAGE": 6,
    "WATER": 7,
}
ID_TO_PASS = {v: k for k, v in PASS_TO_ID.items()}

DEFAULT_PASSES = ("BASE", "FILL", "LICHEN", "MOSS", "DABS", "FLECKS")
FLOW_MODES = ("AUTO", "CURVES", "CURVATURE", "GRAIN", "DOWNHILL")
LIGHTING_MODES = ("PAINTED", "SCENE_LIT")
WORLD_MODES = ("KEEP", "PAINTERLY")
EXPORT_MODES = ("REALIZED_CARDS", "UV_TEXTURE")

# Hard safety limits preventing OOM on huge sculpted/scanned clay assets.
DEFAULT_MAX_STROKES = 18000
MAX_STROKES_LIMIT = 60000
MAX_SHELL_VERTS = 1200000
MAX_PROXY_VERTS = 200000
ATLAS_GRID_SIZE = 4  # 4x4 = 16 distinct procedural brush tiles
ATLAS_TILE_PX = 256
ATLAS_SIZE_PX = ATLAS_GRID_SIZE * ATLAS_TILE_PX  # 1024x1024

# Curated Opus 5.6 XHigh visual presets (sRGB/linear parameters calibrated against Aaron Porter's 26-step look).
STYLE_PRESETS = {
    "GOUACHE": {
        "label": "Gouache (Painterly)",
        "glaze_mode": "OPAQUE",
        "width_frac_base": 0.068,
        "width_frac_fill": 0.036,
        "width_frac_dab": 0.018,
        "aspect_ratio": 2.6,
        "mean_layers_base": 2.5,
        "mean_layers_fill": 1.4,
        "mean_layers_dab": 0.50,
        "fleck_density": 0.07,
        "solid_core": 0.68,
        "gap_base": 0.10,
        "gap_fill": 0.28,
        "gap_dab": 0.40,
        "dry_tail": 0.34,
        "edge_rag": 0.22,
        "facet": 0.84,
        "bands": 4,
        "band_softness": 0.14,
        "jitter_hue_deg": 6.5,
        "jitter_val": 0.075,
        "lit_hue_shift_deg": 5.0,
        "shadow_hue_shift_deg": -10.0,
        "shadow_val_scale": 0.44,
        "shadow_sat_boost": 1.10,
        "cavity_strength": 0.50,
        "overhang_ratio": 0.25,
        "color_bleed": 0.25,
        "edge_darken": 0.10,
        "ridge_relief": 0.0,
        "glaze_density": 0.0,
        "paper_tooth": 0.48,
        "paper_granulation": 0.10,
        "paper_fray": 0.45,
        "paper_show": 0.12,
        "paper_edge_darken": 0.08,
        "paper_noon_srgb": (0.96, 0.94, 0.88),
        "paper_sunset_srgb": (0.97, 0.87, 0.78),
    },
    "WATERCOLOR": {
        "label": "Watercolor",
        "glaze_mode": "MULTIPLY",
        "width_frac_base": 0.088,
        "width_frac_fill": 0.044,
        "width_frac_dab": 0.018,
        "aspect_ratio": 2.6,
        "mean_layers_base": 1.6,
        "mean_layers_fill": 0.8,
        "mean_layers_dab": 0.20,
        "fleck_density": 0.025,
        "solid_core": 0.92,
        "gap_base": 0.02,
        "gap_fill": 0.08,
        "gap_dab": 0.14,
        "dry_tail": 0.14,
        "edge_rag": 0.10,
        "facet": 0.40,
        "bands": 5,
        "band_softness": 0.32,
        "jitter_hue_deg": 3.5,
        "jitter_val": 0.04,
        "lit_hue_shift_deg": 4.0,
        "shadow_hue_shift_deg": -8.0,
        "shadow_val_scale": 0.48,
        "shadow_sat_boost": 1.08,
        "cavity_strength": 0.32,
        "overhang_ratio": 0.12,
        "color_bleed": 0.55,
        "edge_darken": 0.35,
        "ridge_relief": 0.0,
        "glaze_density": 0.26,
        "paper_tooth": 0.78,
        "paper_granulation": 0.22,
        "paper_fray": 0.55,
        "paper_show": 0.42,
        "paper_edge_darken": 0.32,
        "paper_noon_srgb": (0.97, 0.95, 0.90),
        "paper_sunset_srgb": (0.98, 0.89, 0.80),
    },
    "OIL_IMPASTO": {
        "label": "Oil Impasto",
        "glaze_mode": "OPAQUE",
        "width_frac_base": 0.060,
        "width_frac_fill": 0.030,
        "width_frac_dab": 0.018,
        "aspect_ratio": 4.0,
        "mean_layers_base": 2.3,
        "mean_layers_fill": 1.4,
        "mean_layers_dab": 0.50,
        "fleck_density": 0.05,
        "solid_core": 0.82,
        "gap_base": 0.03,
        "gap_fill": 0.12,
        "gap_dab": 0.22,
        "dry_tail": 0.10,
        "edge_rag": 0.11,
        "facet": 0.72,
        "bands": 5,
        "band_softness": 0.18,
        "jitter_hue_deg": 7.0,
        "jitter_val": 0.065,
        "lit_hue_shift_deg": 6.0,
        "shadow_hue_shift_deg": -12.0,
        "shadow_val_scale": 0.38,
        "shadow_sat_boost": 1.15,
        "cavity_strength": 0.46,
        "overhang_ratio": 0.20,
        "color_bleed": 0.15,
        "edge_darken": 0.04,
        "ridge_relief": 0.38,
        "glaze_density": 0.0,
        "paper_tooth": 0.22,
        "paper_granulation": 0.03,
        "paper_fray": 0.18,
        "paper_show": 0.0,
        "paper_edge_darken": 0.0,
        "paper_noon_srgb": (0.93, 0.90, 0.84),
        "paper_sunset_srgb": (0.94, 0.84, 0.74),
    },
    "DRY_BRUSH": {
        "label": "Dry Brush",
        "glaze_mode": "OPAQUE",
        "width_frac_base": 0.066,
        "width_frac_fill": 0.032,
        "width_frac_dab": 0.014,
        "aspect_ratio": 5.2,
        "mean_layers_base": 1.5,
        "mean_layers_fill": 1.0,
        "mean_layers_dab": 0.45,
        "fleck_density": 0.06,
        "solid_core": 0.34,
        "gap_base": 0.28,
        "gap_fill": 0.46,
        "gap_dab": 0.62,
        "dry_tail": 0.55,
        "edge_rag": 0.28,
        "facet": 0.68,
        "bands": 3,
        "band_softness": 0.10,
        "jitter_hue_deg": 4.0,
        "jitter_val": 0.06,
        "lit_hue_shift_deg": 4.5,
        "shadow_hue_shift_deg": -8.5,
        "shadow_val_scale": 0.42,
        "shadow_sat_boost": 1.08,
        "cavity_strength": 0.52,
        "overhang_ratio": 0.34,
        "color_bleed": 0.06,
        "edge_darken": 0.04,
        "ridge_relief": 0.06,
        "glaze_density": 0.0,
        "paper_tooth": 0.72,
        "paper_granulation": 0.16,
        "paper_fray": 0.82,
        "paper_show": 0.22,
        "paper_edge_darken": 0.04,
        "paper_noon_srgb": (0.96, 0.94, 0.89),
        "paper_sunset_srgb": (0.97, 0.88, 0.79),
    },
    "INK_WASH": {
        "label": "Ink Wash",
        "glaze_mode": "MONOCHROME_MULTIPLY",
        "width_frac_base": 0.082,
        "width_frac_fill": 0.038,
        "width_frac_dab": 0.013,
        "aspect_ratio": 4.4,
        "mean_layers_base": 1.3,
        "mean_layers_fill": 0.6,
        "mean_layers_dab": 0.25,
        "fleck_density": 0.025,
        "solid_core": 0.84,
        "gap_base": 0.04,
        "gap_fill": 0.14,
        "gap_dab": 0.42,
        "dry_tail": 0.30,
        "edge_rag": 0.14,
        "facet": 0.42,
        "bands": 3,
        "band_softness": 0.22,
        "jitter_hue_deg": 0.0,
        "jitter_val": 0.05,
        "lit_hue_shift_deg": 0.0,
        "shadow_hue_shift_deg": 0.0,
        "shadow_val_scale": 0.36,
        "shadow_sat_boost": 1.0,
        "cavity_strength": 0.62,
        "overhang_ratio": 0.22,
        "color_bleed": 0.48,
        "edge_darken": 0.28,
        "ridge_relief": 0.0,
        "glaze_density": 0.32,
        "paper_tooth": 0.64,
        "paper_granulation": 0.18,
        "paper_fray": 0.68,
        "paper_show": 0.52,
        "paper_edge_darken": 0.24,
        "paper_noon_srgb": (0.95, 0.93, 0.87),
        "paper_sunset_srgb": (0.96, 0.89, 0.80),
    },
}

PAPER_CONFIG_SCHEMA = obj({
    "enabled": boolean(True),
    "tooth": nullable(number(0.0, 1.0)),
    "tooth_scale": nullable(number(2.0, 60.0)),
    "granulation": nullable(number(0.0, 1.0)),
    "fray": nullable(number(0.0, 1.0)),
    "fray_angle_deg": nullable(number(-180.0, 180.0)),
    "edge_darken": nullable(number(0.0, 1.0)),
    "paper_show": nullable(number(0.0, 1.0)),
    "sky_tint": boolean(True),
    "paper_noon_srgb": nullable(array(number(0.0, 1.0), 3, 3)),
    "paper_sunset_srgb": nullable(array(number(0.0, 1.0), 3, 3)),
})

ANIMATE_TOD_SCHEMA = obj({
    "frame_start": integer(1, 10000, 1),
    "frame_end": integer(2, 10000, 72),
    "tod_start": number(0.0, 1.0, 0.0),
    "tod_end": number(0.0, 1.0, 1.0),
})

WATER_CONFIG_SCHEMA = obj({
    "depth_scale": number(0.05, 20.0, 1.2),
    "max_depth": number(0.1, 50.0, 4.0),
    "caustic_scale": number(0.5, 40.0, 6.5),
    "caustic_width": number(0.01, 0.4, 0.09),
    "caustic_warp": number(0.0, 2.0, 0.45),
    "caustic_strength": number(0.0, 2.0, 0.85),
    "flow_speed": number(0.0, 5.0, 0.35),
    "flow_angle_deg": number(-180.0, 180.0, 15.0),
    "reflection_strength": number(0.0, 1.5, 0.55),
    "shallow_color": nullable(array(number(0.0, 1.0), 3, 3)),
    "deep_color": nullable(array(number(0.0, 1.0), 3, 3)),
    "wash_bands": number(0.0, 1.0, 0.45),
    "shore_foam_depth": number(0.0, 1.0, 0.14),
})

EXPORT_CONFIG_SCHEMA = obj({
    "mode": enum(EXPORT_MODES, "REALIZED_CARDS"),
    "path": text(512),
    "texture_size": integer(256, 4096, 1024),
    "overwrite": boolean(False),
}, required=("mode", "path"))

PAINTERLY_STUDIO_SCHEMA = obj({
    "operation": enum(PAINTERLY_OPS, "INSPECT"),
    "target_object": nullable(text(128)),
    "target_objects": array(text(128), 0, 32, []),
    "water_objects": array(text(128), 0, 16, []),
    "terrain_object": nullable(text(128)),
    "flow_curves": array(text(128), 0, 32, []),
    "sun_object": nullable(text(128)),
    "style": enum(PAINTERLY_STYLES, "GOUACHE"),
    "passes": array(enum(PAINTERLY_PASSES, "BASE"), 0, 8, list(DEFAULT_PASSES)),
    "density": number(0.15, 3.0, 1.0),
    "brush_scale": number(0.25, 3.0, 1.0),
    "seed": integer(0, 2147483647, 42),
    "flow_mode": enum(FLOW_MODES, "AUTO"),
    "grain_direction": nullable(array(number(-1.0, 1.0), 3, 3)),
    "lighting_mode": enum(LIGHTING_MODES, "PAINTED"),
    "facet": nullable(number(0.0, 1.0)),
    "overhang": nullable(number(0.0, 1.0)),
    "view_adapt": number(0.0, 1.0, 0.0),
    "assign_base_colors": boolean(False),
    "base_color_override": nullable(array(number(0.0, 1.0), 3, 3)),
    "include_underpaint": boolean(True),
    "time_of_day": nullable(number(0.0, 1.0)),
    "animate": nullable(ANIMATE_TOD_SCHEMA),
    "world_mode": enum(WORLD_MODES, "KEEP"),
    "paper": nullable(PAPER_CONFIG_SCHEMA),
    "water": nullable(WATER_CONFIG_SCHEMA),
    "max_strokes": integer(100, MAX_STROKES_LIMIT, DEFAULT_MAX_STROKES),
    "export": nullable(EXPORT_CONFIG_SCHEMA),
    "alias": nullable(text(64)),
    "dry_run": boolean(False),
    "receipt": boolean(True),
}, required=("operation",))

PAINTERLY_STUDIO_SCHEMAS = {"painterly_studio_ops": PAINTERLY_STUDIO_SCHEMA}
PAINTERLY_STUDIO_SCENE_KINDS = frozenset({"painterly_studio_ops"})
PAINTERLY_STUDIO_GEOMETRY_KEEPS = ("painterly_studio_ops",)
PAINTERLY_STUDIO_MUTATIONS = {
    "painterly_studio_ops": ("scene", "object", "mesh", "material", "compositor", "animation", "world"),
}

PAINTERLY_STUDIO_NOTES = {
    "painterly_studio_ops": (
        "3D Painterly Brushstroke & Watercolor/Gouache/Oil Studio (Rest-Bound Stroke Shell, zero external weights, "
        "identical EEVEE 5.3 & Cycles look across macOS/Windows/Linux). Turns any clay, sculpted, rigged, or "
        "UV-less mesh into relightable 3D surface-anchored 3-point brush ribbons (wide base, gap fill, lichen, "
        "damp-ledge moss, tonal dabs, pale grain flecks, foliage clumps) with shared 16-tile procedural bristle "
        "atlas, clustered silhouette overhangs, deformation-safe barycentric + rest_position fallback skinning, "
        "opaque depth-tinted painterly water (GN raycast depth + 2-phase warped Voronoi caustics + flow reflections), "
        "terminal Blender 5.3 Paper & Dry-Brush Silhouette compositor effect, C Simple Expression noon-to-sunset "
        "relighting (angelo_painterly_tod), and instant GLB REALIZED_CARDS / UV_TEXTURE export."
    ),
}


def clean_painterly_name(raw: str, fallback: str = "Painterly") -> str:
    """Return a clean datablock-safe name prefix (pure stdlib, NO_NUMPY_OK)."""
    txt = "".join(ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_" for ch in str(raw or "")).strip("._")
    return (txt or fallback)[:48]


def canonical_export_path(raw_path: str, mode: str = "REALIZED_CARDS") -> str:
    """Normalize export suffix BEFORE path-guard validation (P1-31, NO_NUMPY_OK).

    Allows strictly ``.glb`` for ``REALIZED_CARDS`` (refusing ``.gltf`` sidecars) and ``.png``
    for ``UV_TEXTURE`` so staging and live writers guard the exact final file path.
    """
    from pathlib import Path

    if not raw_path or not str(raw_path).strip():
        raise ValueError("BAKE_EXPORT requires a non-empty export.path")
    p = Path(str(raw_path).strip())
    emode = str(mode or "REALIZED_CARDS").upper()
    suf = p.suffix.lower()
    if emode == "UV_TEXTURE":
        if suf and suf != ".png":
            raise ValueError(f"UV_TEXTURE export only supports .png output (got {suf!r})")
        return str(p if suf == ".png" else p.with_suffix(".png"))
    if suf == ".gltf":
        raise ValueError("REALIZED_CARDS export only supports self-contained .glb (not .gltf with sidecar files)")
    if suf and suf != ".glb":
        raise ValueError(f"REALIZED_CARDS export only supports .glb output (got {suf!r})")
    return str(p if suf == ".glb" else p.with_suffix(".glb"))


def get_style_preset(style: str) -> dict:
    """Return a copy of the preset dict for ``style`` (defaults to ``GOUACHE``)."""
    key = str(style or "GOUACHE").upper()
    return dict(STYLE_PRESETS.get(key, STYLE_PRESETS["GOUACHE"]))
