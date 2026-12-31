# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, fabric presets, wavelength calibration & cross-field rules for ``flex_folds_ops`` (NO_NUMPY_OK).

100% clean-room Angelo v4.1.0 implementation: zero mesh deformation, post-armature Geometry Nodes
anisotropic strain & per-zone pure-C swing drivers, EEVEE Next = Cycles procedural crease & sheer-stretch
shading, interactive fold-zone gizmos, drawn crease strokes, resting-wrinkle suppression, safe live bend
preview, verbatim 1-click removal, and MIT cross-engine runtime shader export.
"""

from __future__ import annotations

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
    text,
)

FLEX_FOLDS_OPS = (
    "INSPECT",
    "LIST_PRESETS",
    "QUICK_SETUP",
    "CONFIGURE",
    "ADD_ZONE",
    "UPDATE_ZONE",
    "REMOVE_ZONE",
    "STAMP_DRAWN_CREASES",
    "RESTING_WRINKLES",
    "PREVIEW_BEND",
    "EXPORT_RUNTIME",
    "REMOVE",
)

FLEX_FABRIC_PRESETS = (
    "STOCKINGS",
    "DENIM",
    "LATEX",
    "COTTON",
    "LEATHER",
    "LOOSE_CLOTH",
    "SOFT_KNIT",
    "SKIN",
)

FLEX_STYLE_TIERS = ("STANDARD", "SOFT", "THIN", "BROAD")
FLEX_STRENGTH_TIERS = ("LIGHT", "NATURAL", "STRONG")
FLEX_BLEND_MODES = ("DARKEN", "MULTIPLY", "REPLACE")

FLEX_BEHAVIORS = (
    "DYNAMIC_CREASES",
    "COMPRESSED_PATTERN",
    "BEND_ANGLE_ONLY",
    "SKIN_CREASES",
    "SOFT_TISSUE",
    "STRETCHED_AREA",
)

FLEX_SHAPES = (
    "PINCH_POINTS",
    "ROLLS",
    "ARCS",
    "ZIGZAG",
    "STACK",
    "DRAWN",
)

FLEX_JOINTS = (
    "AUTO",
    "ALL_BODY",
    "KNEES",
    "ANKLES",
    "TOES",
    "HIPS",
    "WAIST",
    "CHEST",
    "ELBOWS",
    "WRISTS",
    "OWN_BONES",
    "FX_FLOAT",
    "PROXIMITY_CONTACT",
)

FLEX_RUNTIME_TARGETS = (
    "VRCHAT_BUILTIN",
    "UNITY_URP",
    "UE5",
    "GODOT_4",
    "THREE_TSL",
    "QUEST_BAKE",
    "ALL",
)

FLEX_RESTING_ACTIONS = ("ADD_PATCH", "AUTO_FIND", "REMOVE_PATCH", "CLEAR", "PREVIEW_COMPARE")
FLEX_PREVIEW_MODES = ("SET", "STOP", "RESET")
FLEX_STROKE_SPACES = ("UV", "OBJECT_REST")
FLEX_PICTURE_SIZES = (256, 512, 1024)

FLEX_MOD_NAME = "Angelo_FlexFolds_GN"
FLEX_GN_GROUP_PREFIX = "Angelo_FlexFolds_GN_"
FLEX_SHADER_GROUP_PREFIX = "Angelo_FlexFolds_Shd_"
FLEX_STATE_PROP = "angelo_flex_folds_v1"
FLEX_ORIG_LINKS_PROP = "angelo_flex_folds_orig_links"
FLEX_MAT_OWNERS_PROP = "angelo_flex_folds_owners"
FLEX_MAT_UUID_PROP = "angelo_flex_folds_uid"
FLEX_PREVIEW_BACKUP_PROP = "angelo_flex_folds_pose_backup"
FLEX_GIZMO_PROP = "angelo_flex_folds_zone_id"

ATTR_REST_POS = "angelo_ff_rest_pos"
ATTR_REST_EDGE_LEN = "angelo_ff_rest_edge_len"
ATTR_COMPRESS = "angelo_ff_compress"
ATTR_STRETCH = "angelo_ff_stretch"
ATTR_AXIS_VEC = "angelo_ff_axis_vec"
ATTR_FOLD_COORD = "angelo_ff_coord"
ATTR_ZONE_MASK = "angelo_ff_zone_mask"
ATTR_STRETCH_ZONE = "angelo_ff_stretch_zone"
ATTR_ZONE_SLOT = "angelo_ff_zone_slot"
ATTR_ZONE_BEND_ONLY = "angelo_ff_zone_bend_only"
ATTR_ZONE_DENSITY = "angelo_ff_zone_density"
ATTR_ZONE_STRENGTH = "angelo_ff_zone_strength"

MAX_RESTING_PATCHES = 8
MAX_ZONES = 32


def fold_wavelength_mm(density, min_spacing_mm=None, max_spacing_mm=None):
    """Single source of truth for fold spatial wavelength (mm) shared by Blender, NumPy, and MIT shaders.

    Density 1..24 maps smoothly from ~140 mm (broad jacket folds) down to ~6 mm (fine tights),
    clamped cleanly into ``[min_spacing_mm, max_spacing_mm]`` when specified.
    """
    d = max(1.0, min(24.0, float(density)))
    wl = 144.0 / d
    if min_spacing_mm is not None and max_spacing_mm is not None:
        lo = max(2.0, float(min_spacing_mm))
        hi = max(lo + 1.0, float(max_spacing_mm))
        wl = max(lo, min(hi, wl))
    return round(wl, 3)


def fold_angular_freq_rad_per_m(density, min_spacing_mm=None, max_spacing_mm=None):
    """Return angular spatial frequency ``2*pi / wavelength_m`` in rad/m (identical across all engines)."""
    import math
    wl_m = fold_wavelength_mm(density, min_spacing_mm, max_spacing_mm) * 0.001
    return (2.0 * math.pi) / max(wl_m, 1e-4)


def blender_wave_scale_for_wavelength(wavelength_mm):
    """Convert target wavelength (mm) into Blender ``ShaderNodeTexWave`` Scale (accounts for internal 20x)."""
    import math
    wl_m = max(0.002, float(wavelength_mm) * 0.001)
    # Blender TexWave SIN evaluates sin(coord * 20.0 * scale); period = 2*pi / (20 * scale).
    return (2.0 * math.pi) / (20.0 * wl_m)


# Map Flex Folds presets onto cloth_fabric_library presets for Quest/mobile physics baking.
FLEX_TO_CLOTH_FABRIC = MappingProxyType({
    "STOCKINGS": "SILK_CHIFFON",
    "DENIM": "HEAVY_DENIM",
    "LATEX": "FAUX_LEATHER",
    "COTTON": "COTTON_POPLIN",
    "LEATHER": "JACKET_LEATHER",
    "LOOSE_CLOTH": "COTTON_JERSEY",
    "SOFT_KNIT": "RIB_KNIT",
    "SKIN": "COTTON_JERSEY",
})

# Calibrated physical/stylized defaults for all 8 cloth & skin families.
FABRIC_PRESET_SPECS = MappingProxyType({
    "STOCKINGS": MappingProxyType({
        "label": "Stockings / Sheer Tights",
        "shape": "ROLLS",
        "behavior": "DYNAMIC_CREASES",
        "density": 14.0,
        "pinch": 0.45,
        "uneven_height": 0.50,
        "softness": 0.45,
        "thin_lines": 0.72,
        "strength_mm": 1.6,
        "stiffness": 0.16,
        "grain_angle_deg": 0.0,
        "grain_influence": 0.35,
        "rest_tension_pct": 4.0,
        "compress_start_pct": 2.5,
        "compress_full_pct": 24.0,
        "response_curve": 0.15,
        "irregularity": 0.35,
        "branching": 0.25,
        "min_spacing_mm": 4.0,
        "max_spacing_mm": 16.0,
        "shadow": 0.65,
        "shadow_blend": "DARKEN",
        "sheen": 0.22,
        "denser_folds": 1.35,
        "enable_sheer_stretch": True,
        "stretch_pct": 90.0,
        "stretch_transparency": 1.65,
    }),
    "DENIM": MappingProxyType({
        "label": "Heavy Denim",
        "shape": "PINCH_POINTS",
        "behavior": "DYNAMIC_CREASES",
        "density": 5.5,
        "pinch": 0.85,
        "uneven_height": 0.75,
        "softness": 0.35,
        "thin_lines": 0.0,
        "strength_mm": 4.2,
        "stiffness": 0.82,
        "grain_angle_deg": 35.0,
        "grain_influence": 0.45,
        "rest_tension_pct": 1.5,
        "compress_start_pct": 4.0,
        "compress_full_pct": 34.0,
        "response_curve": -0.10,
        "irregularity": 0.60,
        "branching": 0.15,
        "min_spacing_mm": 18.0,
        "max_spacing_mm": 52.0,
        "shadow": 0.75,
        "shadow_blend": "DARKEN",
        "sheen": 0.06,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 35.0,
        "stretch_transparency": 0.0,
    }),
    "LATEX": MappingProxyType({
        "label": "Glossy Latex / Vinyl",
        "shape": "PINCH_POINTS",
        "behavior": "DYNAMIC_CREASES",
        "density": 9.0,
        "pinch": 0.90,
        "uneven_height": 0.65,
        "softness": 0.22,
        "thin_lines": 0.35,
        "strength_mm": 2.8,
        "stiffness": 0.38,
        "grain_angle_deg": 0.0,
        "grain_influence": 0.15,
        "rest_tension_pct": 6.0,
        "compress_start_pct": 3.0,
        "compress_full_pct": 26.0,
        "response_curve": 0.25,
        "irregularity": 0.40,
        "branching": 0.20,
        "min_spacing_mm": 8.0,
        "max_spacing_mm": 28.0,
        "shadow": 0.90,
        "shadow_blend": "DARKEN",
        "sheen": 0.58,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 70.0,
        "stretch_transparency": 0.0,
    }),
    "COTTON": MappingProxyType({
        "label": "Tailored Cotton",
        "shape": "PINCH_POINTS",
        "behavior": "DYNAMIC_CREASES",
        "density": 7.5,
        "pinch": 0.75,
        "uneven_height": 0.70,
        "softness": 0.50,
        "thin_lines": 0.0,
        "strength_mm": 3.0,
        "stiffness": 0.48,
        "grain_angle_deg": 0.0,
        "grain_influence": 0.25,
        "rest_tension_pct": 2.0,
        "compress_start_pct": 3.5,
        "compress_full_pct": 30.0,
        "response_curve": 0.0,
        "irregularity": 0.55,
        "branching": 0.30,
        "min_spacing_mm": 12.0,
        "max_spacing_mm": 36.0,
        "shadow": 0.55,
        "shadow_blend": "DARKEN",
        "sheen": 0.08,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 40.0,
        "stretch_transparency": 0.0,
    }),
    "LEATHER": MappingProxyType({
        "label": "Structured Leather",
        "shape": "ROLLS",
        "behavior": "DYNAMIC_CREASES",
        "density": 4.2,
        "pinch": 0.65,
        "uneven_height": 0.60,
        "softness": 0.42,
        "thin_lines": 0.0,
        "strength_mm": 5.0,
        "stiffness": 0.78,
        "grain_angle_deg": 10.0,
        "grain_influence": 0.20,
        "rest_tension_pct": 1.0,
        "compress_start_pct": 4.5,
        "compress_full_pct": 38.0,
        "response_curve": -0.15,
        "irregularity": 0.50,
        "branching": 0.20,
        "min_spacing_mm": 20.0,
        "max_spacing_mm": 62.0,
        "shadow": 0.80,
        "shadow_blend": "DARKEN",
        "sheen": 0.32,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 25.0,
        "stretch_transparency": 0.0,
    }),
    "LOOSE_CLOTH": MappingProxyType({
        "label": "Loose Draping Cloth",
        "shape": "ROLLS",
        "behavior": "DYNAMIC_CREASES",
        "density": 6.0,
        "pinch": 0.50,
        "uneven_height": 0.80,
        "softness": 0.65,
        "thin_lines": 0.0,
        "strength_mm": 4.5,
        "stiffness": 0.22,
        "grain_angle_deg": 0.0,
        "grain_influence": 0.20,
        "rest_tension_pct": 0.0,
        "compress_start_pct": 2.0,
        "compress_full_pct": 28.0,
        "response_curve": 0.10,
        "irregularity": 0.70,
        "branching": 0.65,
        "min_spacing_mm": 16.0,
        "max_spacing_mm": 55.0,
        "shadow": 0.50,
        "shadow_blend": "DARKEN",
        "sheen": 0.10,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 45.0,
        "stretch_transparency": 0.0,
    }),
    "SOFT_KNIT": MappingProxyType({
        "label": "Soft Knit / Sweater",
        "shape": "ROLLS",
        "behavior": "DYNAMIC_CREASES",
        "density": 7.0,
        "pinch": 0.40,
        "uneven_height": 0.55,
        "softness": 0.72,
        "thin_lines": 0.10,
        "strength_mm": 3.4,
        "stiffness": 0.35,
        "grain_angle_deg": 0.0,
        "grain_influence": 0.55,
        "rest_tension_pct": 2.5,
        "compress_start_pct": 3.0,
        "compress_full_pct": 32.0,
        "response_curve": 0.05,
        "irregularity": 0.45,
        "branching": 0.35,
        "min_spacing_mm": 10.0,
        "max_spacing_mm": 30.0,
        "shadow": 0.60,
        "shadow_blend": "DARKEN",
        "sheen": 0.14,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 60.0,
        "stretch_transparency": 0.0,
    }),
    "SKIN": MappingProxyType({
        "label": "Skin & Soft Tissue Creases",
        "shape": "ROLLS",
        "behavior": "SOFT_TISSUE",
        "density": 14.0,
        "pinch": 0.30,
        "uneven_height": 0.45,
        "softness": 0.80,
        "thin_lines": 0.45,
        "strength_mm": 1.1,
        "stiffness": 0.25,
        "grain_angle_deg": 0.0,
        "grain_influence": 0.10,
        "rest_tension_pct": 1.5,
        "compress_start_pct": 2.0,
        "compress_full_pct": 22.0,
        "response_curve": 0.15,
        "irregularity": 0.50,
        "branching": 0.40,
        "min_spacing_mm": 3.0,
        "max_spacing_mm": 12.0,
        "shadow": 0.38,
        "shadow_blend": "MULTIPLY",
        "sheen": 0.16,
        "denser_folds": 1.0,
        "enable_sheer_stretch": False,
        "stretch_pct": 40.0,
        "stretch_transparency": 0.0,
    }),
})

STYLE_MULTIPLIERS = MappingProxyType({
    "STANDARD": MappingProxyType({"density": 1.0, "softness": 1.0, "thin_lines": 1.0, "spacing": 1.0}),
    "SOFT": MappingProxyType({"density": 0.85, "softness": 1.35, "thin_lines": 0.6, "spacing": 1.15}),
    "THIN": MappingProxyType({"density": 1.45, "softness": 0.72, "thin_lines": 1.5, "spacing": 0.72}),
    "BROAD": MappingProxyType({"density": 0.65, "softness": 1.20, "thin_lines": 0.35, "spacing": 1.45}),
})

STRENGTH_MULTIPLIERS = MappingProxyType({
    "LIGHT": MappingProxyType({"strength": 0.55, "shadow": 0.65}),
    "NATURAL": MappingProxyType({"strength": 1.0, "shadow": 1.0}),
    "STRONG": MappingProxyType({"strength": 1.65, "shadow": 1.45}),
})

JOINT_DEFAULTS = MappingProxyType({
    "KNEES": MappingProxyType({"density": 11.0, "along_cm": 12.0, "across_cm": 9.0, "start_deg": 12.0, "full_deg": 105.0, "wrap": True, "all_round": False, "mirror": True}),
    "ANKLES": MappingProxyType({"density": 10.0, "along_cm": 9.0, "across_cm": 7.0, "start_deg": 8.0, "full_deg": 55.0, "wrap": True, "all_round": False, "mirror": True}),
    "TOES": MappingProxyType({"density": 14.0, "along_cm": 6.0, "across_cm": 5.0, "start_deg": 6.0, "full_deg": 45.0, "wrap": False, "all_round": False, "mirror": True}),
    "HIPS": MappingProxyType({"density": 6.5, "along_cm": 16.0, "across_cm": 12.0, "start_deg": 10.0, "full_deg": 95.0, "wrap": True, "all_round": False, "mirror": True}),
    "WAIST": MappingProxyType({"density": 4.5, "along_cm": 24.0, "across_cm": 14.0, "start_deg": 6.0, "full_deg": 55.0, "wrap": True, "all_round": True, "mirror": False}),
    "CHEST": MappingProxyType({"density": 5.5, "along_cm": 18.0, "across_cm": 12.0, "start_deg": 8.0, "full_deg": 50.0, "wrap": False, "all_round": False, "mirror": False}),
    "ELBOWS": MappingProxyType({"density": 10.0, "along_cm": 10.0, "across_cm": 8.0, "start_deg": 12.0, "full_deg": 110.0, "wrap": True, "all_round": False, "mirror": True}),
    "WRISTS": MappingProxyType({"density": 12.0, "along_cm": 7.0, "across_cm": 5.5, "start_deg": 10.0, "full_deg": 65.0, "wrap": True, "all_round": False, "mirror": True}),
})

# Default high-contrast swatch when switching to REPLACE without explicit custom_colors
# so creases immediately show visibly on pure #000000 black cloth.
DEFAULT_REPLACE_COLOR = [0.28, 0.34, 0.42]

# Operation-specific field guide published in LIST_PRESETS so agents never guess from the flat schema.
OPERATION_FIELD_MAP = MappingProxyType({
    "INSPECT": ("target_object", "armature"),
    "LIST_PRESETS": (),
    "QUICK_SETUP": (
        "target_object", "armature", "material_name", "fabric_preset", "style", "strength_tier",
        "joints", "include_sheer_stretch", "shadow_blend", "shadow_color", "custom_colors",
        "spawn_gizmos", "allow_shared_material",
    ),
    "CONFIGURE": (
        "target_object", "armature", "material_name", "fabric_preset", "style", "strength_tier",
        "shape", "density", "pinch", "uneven_height", "softness", "thin_lines", "strength_mm",
        "stiffness", "grain_angle_deg", "grain_influence", "rest_tension_pct",
        "compress_start_pct", "compress_full_pct", "response_curve", "irregularity", "branching",
        "min_spacing_mm", "max_spacing_mm", "shadow", "shadow_blend", "sheen", "custom_colors",
        "shadow_color", "highlight_color", "denser_folds", "include_sheer_stretch",
        "stretch_pct", "stretch_transparency", "distance_cull_enabled", "distance_cull_m",
        "amount", "depth", "mask_image", "show_compression",
    ),
    "ADD_ZONE": ("target_object", "armature", "zone", "spawn_gizmos"),
    "UPDATE_ZONE": ("target_object", "armature", "zone_id", "zone", "sync_from_gizmos", "spawn_gizmos"),
    "REMOVE_ZONE": ("target_object", "armature", "zone_id"),
    "STAMP_DRAWN_CREASES": ("target_object", "material_name", "strokes", "stroke_space", "picture_size"),
    "RESTING_WRINKLES": ("target_object", "material_name", "resting_action", "patch_id", "patch", "max_auto_patches", "preview_before_after"),
    "PREVIEW_BEND": ("target_object", "armature", "preview_mode", "preview_joint", "bend_deg", "direction_deg", "show_compression"),
    "EXPORT_RUNTIME": ("target_object", "runtime_target", "output_dir", "dry_run", "bake_resolution", "include_vrchat_menu_toggle", "overwrite"),
    "REMOVE": ("target_object", "armature"),
})


def resolve_fabric_config(preset="COTTON", style="STANDARD", strength_tier="NATURAL", overrides=None):
    """Merge fabric preset + style/strength tiers + explicit parameter overrides (pure Python)."""
    p_key = str(preset or "COTTON").upper()
    if p_key not in FABRIC_PRESET_SPECS:
        raise ValueError(f"Unknown flex_folds fabric_preset {preset!r}; expected one of {FLEX_FABRIC_PRESETS}")
    st_key = str(style or "STANDARD").upper()
    if st_key not in STYLE_MULTIPLIERS:
        raise ValueError(f"Unknown flex_folds style {style!r}; expected one of {FLEX_STYLE_TIERS}")
    str_key = str(strength_tier or "NATURAL").upper()
    if str_key not in STRENGTH_MULTIPLIERS:
        raise ValueError(f"Unknown flex_folds strength_tier {strength_tier!r}; expected one of {FLEX_STRENGTH_TIERS}")

    cfg = dict(FABRIC_PRESET_SPECS[p_key])
    sm = STYLE_MULTIPLIERS[st_key]
    tm = STRENGTH_MULTIPLIERS[str_key]
    cfg["fabric_preset"] = p_key
    cfg["style"] = st_key
    cfg["strength_tier"] = str_key
    cfg["density"] = round(max(1.0, min(24.0, cfg["density"] * sm["density"])), 3)
    cfg["softness"] = round(max(0.0, min(1.0, cfg["softness"] * sm["softness"])), 3)
    cfg["thin_lines"] = round(max(0.0, min(1.0, cfg["thin_lines"] * sm["thin_lines"])), 3)
    cfg["min_spacing_mm"] = round(max(1.0, min(60.0, cfg["min_spacing_mm"] * sm["spacing"])), 2)
    cfg["max_spacing_mm"] = round(max(cfg["min_spacing_mm"] + 1.0, min(100.0, cfg["max_spacing_mm"] * sm["spacing"])), 2)
    cfg["strength_mm"] = round(max(0.1, min(18.0, cfg["strength_mm"] * tm["strength"])), 3)
    cfg["shadow"] = round(max(0.0, min(3.0, cfg["shadow"] * tm["shadow"])), 3)
    cfg.setdefault("custom_colors", False)
    cfg.setdefault("shadow_color", [0.06, 0.05, 0.08])
    cfg.setdefault("highlight_color", [0.95, 0.96, 1.0])
    # Distance culling defaults OFF in Blender (so long-lens renders stay crisp) and ON for game export.
    cfg.setdefault("distance_cull_enabled", False)
    cfg.setdefault("distance_cull_m", 8.0)
    cfg.setdefault("amount", 1.0)
    cfg.setdefault("depth", 1.0)
    cfg.setdefault("show_compression", False)
    cfg.setdefault("mask_image", "")

    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if v is not None and k in cfg:
                cfg[k] = v
        if isinstance(cfg.get("shadow_color"), (list, tuple)) and len(cfg["shadow_color"]) >= 3:
            cfg["shadow_color"] = [round(max(0.0, min(1.0, float(c))), 4) for c in cfg["shadow_color"][:3]]
        if isinstance(cfg.get("highlight_color"), (list, tuple)) and len(cfg["highlight_color"]) >= 3:
            cfg["highlight_color"] = [round(max(0.0, min(1.0, float(c))), 4) for c in cfg["highlight_color"][:3]]
        cfg["shadow_blend"] = str(cfg.get("shadow_blend", "DARKEN")).upper()
        if cfg["shadow_blend"] not in FLEX_BLEND_MODES:
            raise ValueError(f"Unsupported shadow_blend {cfg['shadow_blend']!r}")
        if float(cfg["max_spacing_mm"]) <= float(cfg["min_spacing_mm"]):
            cfg["max_spacing_mm"] = round(float(cfg["min_spacing_mm"]) + 1.0, 2)
        if float(cfg["compress_full_pct"]) <= float(cfg["compress_start_pct"]):
            cfg["compress_full_pct"] = round(float(cfg["compress_start_pct"]) + 1.0, 2)
    cfg["wavelength_mm"] = fold_wavelength_mm(cfg["density"], cfg["min_spacing_mm"], cfg["max_spacing_mm"])
    return cfg


_RGB = lambda default: array(number(0.0, 1.0), 3, 3, default)  # noqa: E731
_VEC3 = lambda default: array(number(-1e4, 1e4), 3, 3, default)  # noqa: E731
_UVBOX = lambda default: array(number(0.0, 1.0), 4, 4, default)  # noqa: E731

# All patchable zone fields are nullable so ``program_spec.validate_program`` NEVER injects defaults
# that overwrite untouched fields during ``UPDATE_ZONE``. Defaults are applied only inside ``ADD_ZONE``.
FLEX_ZONE_SCHEMA = obj({
    "zone_id": nullable(text(64)),
    "joint": nullable(enum(FLEX_JOINTS)),
    "behavior": nullable(enum(FLEX_BEHAVIORS)),
    "shape": nullable(enum(FLEX_SHAPES)),
    "anchor_bone": nullable(text(64)),
    "moving_bone": nullable(text(64)),
    "fx_param": nullable(text(64)),
    "fx_value": nullable(number(0.0, 1.0)),
    "proximity_target": NULLABLE_POINTER,
    "center": nullable(_VEC3([0.0, 0.0, 0.5])),
    "rotation_deg": nullable(_VEC3([0.0, 0.0, 0.0])),
    "along_cm": nullable(number(2.0, 40.0)),
    "across_cm": nullable(number(1.0, 30.0)),
    "strength_mm": nullable(number(0.1, 18.0)),
    "density": nullable(number(1.0, 24.0)),
    "pinch": nullable(number(0.0, 1.0)),
    "uneven_height": nullable(number(0.0, 1.0)),
    "softness": nullable(number(0.0, 1.0)),
    "thin_lines": nullable(number(0.0, 1.0)),
    "start_deg": nullable(number(0.0, 120.0)),
    "full_deg": nullable(number(5.0, 170.0)),
    "sensitivity_pct": nullable(number(25.0, 200.0)),
    "grow_from_bend": nullable(boolean(True)),
    "wrap": nullable(boolean(True)),
    "all_round": nullable(boolean(False)),
    "mirror": nullable(boolean(True)),
    "enabled": nullable(boolean(True)),
    "spawn_gizmo": nullable(boolean(False)),
})

FLEX_STROKE_SCHEMA = obj({
    "points": array(array(number(-1e4, 1e4), 2, 3), 2, 128),
    "thickness_mm": number(1.5, 30.0, 10.0),
    "strength": number(0.1, 1.0, 1.0),
    "stamp_shape": enum(("LINE", "ARC", "PINCH", "V_CREASE"), "LINE"),
    "stamp_rotation_deg": number(-180.0, 180.0, 0.0),
}, required=("points",))

FLEX_RESTING_PATCH_SCHEMA = obj({
    "patch_id": nullable(text(64)),
    "target_uv_box": _UVBOX([0.35, 0.35, 0.55, 0.55]),
    "source_uv_box": _UVBOX([0.10, 0.10, 0.25, 0.25]),
    "hide_when_straight": number(0.0, 1.0, 1.0),
    "show_when_bent": number(0.0, 1.0, 0.65),
    "keep_stitch_size": boolean(True),
    "green_box_scale": number(0.1, 1.0, 0.7),
})

# ``fabric_preset``, ``style``, and ``strength_tier`` are nullable so ``CONFIGURE`` never silently
# resets a STOCKINGS/LATEX/DENIM material back to COTTON when validated through ``angelo_scene_program``.
FLEX_FOLDS_SCHEMA = obj({
    "operation": enum(FLEX_FOLDS_OPS, "INSPECT"),
    "target_object": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    "material_name": nullable(text(64)),
    # Quick setup & material presets (nullable so CONFIGURE preserves existing preset unless passed)
    "fabric_preset": nullable(enum(FLEX_FABRIC_PRESETS)),
    "style": nullable(enum(FLEX_STYLE_TIERS)),
    "strength_tier": nullable(enum(FLEX_STRENGTH_TIERS)),
    "joints": array(enum(FLEX_JOINTS, "KNEES"), 0, 12, []),
    "include_sheer_stretch": nullable(boolean(False)),
    "allow_shared_material": boolean(False),
    # Fabric behavior & crease lighting
    "shape": nullable(enum(FLEX_SHAPES)),
    "density": nullable(number(1.0, 24.0)),
    "pinch": nullable(number(0.0, 1.0)),
    "uneven_height": nullable(number(0.0, 1.0)),
    "softness": nullable(number(0.0, 1.0)),
    "thin_lines": nullable(number(0.0, 1.0)),
    "strength_mm": nullable(number(0.1, 18.0)),
    "stiffness": nullable(number(0.0, 1.0)),
    "grain_angle_deg": nullable(number(-60.0, 60.0)),
    "grain_influence": nullable(number(0.0, 1.0)),
    "rest_tension_pct": nullable(number(0.0, 12.0)),
    "compress_start_pct": nullable(number(0.0, 40.0)),
    "compress_full_pct": nullable(number(0.5, 85.0)),
    "response_curve": nullable(number(-1.0, 1.0)),
    "irregularity": nullable(number(0.0, 1.0)),
    "branching": nullable(number(0.0, 1.0)),
    "min_spacing_mm": nullable(number(1.0, 60.0)),
    "max_spacing_mm": nullable(number(2.0, 100.0)),
    "shadow": nullable(number(0.0, 3.0)),
    "shadow_blend": nullable(enum(FLEX_BLEND_MODES)),
    "sheen": nullable(number(0.0, 1.0)),
    "custom_colors": nullable(boolean(False)),
    "shadow_color": nullable(_RGB([0.28, 0.34, 0.42])),
    "highlight_color": nullable(_RGB([0.95, 0.96, 1.0])),
    "denser_folds": nullable(number(0.0, 2.0)),
    "stretch_pct": nullable(number(5.0, 200.0)),
    "stretch_transparency": nullable(number(0.0, 3.0)),
    "distance_cull_enabled": nullable(boolean(False)),
    "distance_cull_m": nullable(number(3.0, 50.0)),
    "amount": nullable(number(0.0, 1.0)),
    "depth": nullable(number(0.0, 3.0)),
    "mask_image": nullable(text(128)),
    "show_compression": nullable(boolean(False)),
    # Zone editing (Track 2)
    "zone_id": nullable(text(64)),
    "zone": nullable(FLEX_ZONE_SCHEMA),
    "spawn_gizmos": boolean(False),
    "sync_from_gizmos": boolean(False),
    # Drawn creases (Track 2)
    "strokes": array(FLEX_STROKE_SCHEMA, 0, 64, []),
    "stroke_space": enum(FLEX_STROKE_SPACES, "UV"),
    "picture_size": integer(256, 1024, 256),
    # Resting-wrinkle suppression (Track 2)
    "resting_action": enum(FLEX_RESTING_ACTIONS, "AUTO_FIND"),
    "patch_id": nullable(text(64)),
    "patch": nullable(FLEX_RESTING_PATCH_SCHEMA),
    "max_auto_patches": integer(1, 8, 4),
    "preview_before_after": enum(("AFTER", "BEFORE"), "AFTER"),
    # Live preview bend (Track 2)
    "preview_mode": enum(FLEX_PREVIEW_MODES, "SET"),
    "preview_joint": enum(FLEX_JOINTS, "KNEES"),
    "bend_deg": number(0.0, 170.0, 75.0),
    "direction_deg": number(-60.0, 60.0, 0.0),
    # Cross-engine MIT runtime export (Track 3)
    "runtime_target": enum(FLEX_RUNTIME_TARGETS, "ALL"),
    "output_dir": nullable(text(512)),
    "dry_run": boolean(False),
    "bake_resolution": integer(128, 2048, 512),
    "include_vrchat_menu_toggle": boolean(True),
    "overwrite": boolean(False),
}, required=("operation",))


def canonical_flex_folds_ops(result, _raw=None):
    """Cross-field validation rules enforced inside ``program_spec.validate_program`` (NO_NUMPY_OK)."""
    p = result["parameters"]
    op = str(p.get("operation") or "INSPECT").upper()
    c0, c1 = p.get("compress_start_pct"), p.get("compress_full_pct")
    if c0 is not None and c1 is not None and float(c1) <= float(c0):
        raise ValueError("flex_folds_ops compress_full_pct must exceed compress_start_pct")
    s0, s1 = p.get("min_spacing_mm"), p.get("max_spacing_mm")
    if s0 is not None and s1 is not None and float(s1) <= float(s0):
        raise ValueError("flex_folds_ops max_spacing_mm must exceed min_spacing_mm")
    z = p.get("zone")
    if isinstance(z, dict):
        d0, d1 = z.get("start_deg"), z.get("full_deg")
        if d0 is not None and d1 is not None and float(d1) <= float(d0):
            raise ValueError("flex_folds_ops zone.full_deg must exceed zone.start_deg")
    if op == "REMOVE_ZONE" and not p.get("zone_id"):
        raise ValueError("flex_folds_ops REMOVE_ZONE requires zone_id")
    if op == "STAMP_DRAWN_CREASES" and not (p.get("strokes") or ()):
        raise ValueError("flex_folds_ops STAMP_DRAWN_CREASES requires at least one stroke in strokes")
    if op == "EXPORT_RUNTIME" and not p.get("output_dir") and not bool(p.get("dry_run", False)):
        raise ValueError("flex_folds_ops EXPORT_RUNTIME requires output_dir (or set dry_run=True to inspect manifest)")


FLEX_FOLDS_SCHEMAS = {"flex_folds_ops": FLEX_FOLDS_SCHEMA}
FLEX_FOLDS_SCENE_KINDS = frozenset({"flex_folds_ops"})
FLEX_FOLDS_MUTATIONS = {
    "flex_folds_ops": ("scene", "object", "mesh", "modifiers", "materials", "images", "armature"),
}
FLEX_FOLDS_GEOMETRY_KEEPS = frozenset({"flex_folds_ops"})
FLEX_FOLDS_READ_ONLY_OPS = frozenset({
    ("flex_folds_ops", "INSPECT"),
    ("flex_folds_ops", "LIST_PRESETS"),
})
FLEX_FOLDS_REF_SPECS = {
    "flex_folds_ops": (("target_object", "armature"), (), ()),
}
FLEX_FOLDS_NOTES = {
    "flex_folds_ops": (
        "Zero-mesh-edit procedural pose-driven clothing creases & sheer stretching (vs wrinkle_tension_maps "
        "baked normal packs for faces/baked-only pipelines): post-armature GN strain + per-zone pure-C "
        "SWING_TWIST_Y drivers, EEVEE=Cycles recessed Pinch/Rolls creases, black-safe DARKEN/MULTIPLY/REPLACE "
        "+ Sheen, sheer-tights stretch + denser folds, 3D gizmos, drawn strokes, resting-wrinkle suppression, "
        "safe PREVIEW_BEND, verbatim REMOVE & MIT VRChat/Unity/UE5/Godot/Three.js/Quest runtime export."
    ),
}


def list_presets_payload():
    """Return compact JSON-serializable preset & per-operation field catalog (NO_NUMPY_OK)."""
    return {
        "fabric_presets": {
            k: {
                "label": v["label"],
                "shape": v["shape"],
                "behavior": v["behavior"],
                "density": v["density"],
                "wavelength_mm": fold_wavelength_mm(v["density"], v["min_spacing_mm"], v["max_spacing_mm"]),
                "stiffness": v["stiffness"],
                "strength_mm": v["strength_mm"],
                "shadow_blend": v["shadow_blend"],
                "sheen": v["sheen"],
                "enable_sheer_stretch": v["enable_sheer_stretch"],
            }
            for k, v in FABRIC_PRESET_SPECS.items()
        },
        "styles": list(FLEX_STYLE_TIERS),
        "strength_tiers": list(FLEX_STRENGTH_TIERS),
        "shadow_blend_modes": list(FLEX_BLEND_MODES),
        "behaviors": list(FLEX_BEHAVIORS),
        "shapes": list(FLEX_SHAPES),
        "joints": list(FLEX_JOINTS),
        "runtime_targets": list(FLEX_RUNTIME_TARGETS),
        "operation_fields": {k: list(v) for k, v in OPERATION_FIELD_MAP.items()},
    }


__all__ = (
    "ATTR_AXIS_VEC",
    "ATTR_COMPRESS",
    "ATTR_FOLD_COORD",
    "ATTR_REST_EDGE_LEN",
    "ATTR_REST_POS",
    "ATTR_STRETCH",
    "ATTR_STRETCH_ZONE",
    "ATTR_ZONE_BEND_ONLY",
    "ATTR_ZONE_DENSITY",
    "ATTR_ZONE_MASK",
    "ATTR_ZONE_SLOT",
    "ATTR_ZONE_STRENGTH",
    "DEFAULT_REPLACE_COLOR",
    "FABRIC_PRESET_SPECS",
    "FLEX_BEHAVIORS",
    "FLEX_BLEND_MODES",
    "FLEX_FABRIC_PRESETS",
    "FLEX_FOLDS_GEOMETRY_KEEPS",
    "FLEX_FOLDS_MUTATIONS",
    "FLEX_FOLDS_NOTES",
    "FLEX_FOLDS_OPS",
    "FLEX_FOLDS_READ_ONLY_OPS",
    "FLEX_FOLDS_REF_SPECS",
    "FLEX_FOLDS_SCENE_KINDS",
    "FLEX_FOLDS_SCHEMA",
    "FLEX_FOLDS_SCHEMAS",
    "FLEX_GIZMO_PROP",
    "FLEX_GN_GROUP_PREFIX",
    "FLEX_JOINTS",
    "FLEX_MAT_OWNERS_PROP",
    "FLEX_MAT_UUID_PROP",
    "FLEX_MOD_NAME",
    "FLEX_ORIG_LINKS_PROP",
    "FLEX_PICTURE_SIZES",
    "FLEX_PREVIEW_BACKUP_PROP",
    "FLEX_PREVIEW_MODES",
    "FLEX_RESTING_ACTIONS",
    "FLEX_RUNTIME_TARGETS",
    "FLEX_SHAPES",
    "FLEX_SHADER_GROUP_PREFIX",
    "FLEX_STATE_PROP",
    "FLEX_STRENGTH_TIERS",
    "FLEX_STROKE_SPACES",
    "FLEX_STYLE_TIERS",
    "FLEX_TO_CLOTH_FABRIC",
    "JOINT_DEFAULTS",
    "MAX_RESTING_PATCHES",
    "MAX_ZONES",
    "OPERATION_FIELD_MAP",
    "STRENGTH_MULTIPLIERS",
    "STYLE_MULTIPLIERS",
    "blender_wave_scale_for_wavelength",
    "canonical_flex_folds_ops",
    "fold_angular_freq_rad_per_m",
    "fold_wavelength_mm",
    "list_presets_payload",
    "resolve_fabric_config",
)
