# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, surface presets and defaults for Image to PBR Studio (pure Python, NO_NUMPY_OK).

Converts a single surface photo or Blender Image into five physically grounded PBR texture maps
(delighted Base Color, Roughness, Tangent-Space Normal, Height/Displacement, Ambient Occlusion,
plus optional Metallic), built locally with zero external dependencies.
"""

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

IMAGE_TO_PBR_PROP = "angelo_image_to_pbr_v1"

IMAGE_TO_PBR_OPS = ("GENERATE", "RETUNE", "INSPECT")
SEAMLESS_MODES = ("OFF", "STITCH", "STAMP")
ASPECT_MODES = ("AUTO", "SQUARE", "SOURCE", "MANUAL")

SURFACE_PRESETS = (
    "AUTO",
    "CERAMIC_TILE",
    "BRICK_STONE",
    "WOOD",
    "FABRIC",
    "CONCRETE_PLASTER",
    "METAL",
    "LEATHER",
    "ORGANIC",
)

DISPLACEMENT_MODES = ("DISPLACEMENT", "BUMP_ONLY", "POM")
NORMAL_FORMATS = ("OPENGL", "DIRECTX")
OUTPUT_MAPS = ("BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO", "METALLIC")
PREVIEW_CHANNELS = ("FINAL", "BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO", "METALLIC")

# Physically grounded defaults per surface category.
# Keys:
# - roughness_min / roughness_max: target [glossy, matte] roughness span
# - delight_strength: low-frequency uneven illumination removal (0..1)
# - shadow_removal: chromaticity-preserving cast-shadow lift (0..1)
# - specular_removal: specular glare suppression (0..1)
# - crevice_depth: narrow grout/mortar/crack recess emphasis (0..1)
# - normal_strength: default baked tangent-normal slope scale
# - displacement_scale: default Displacement/POM scale (meters)
# - height_polarity: "AUTO_GROUT" (geometry-based light/dark mortar), "DARK_LOW", or "BRIGHT_LOW"
# - edge_wear_sign: -1.0 smoother worn edges (metal/leather/wood), +1.0 rougher chipped edges (stone/brick)
# - metallic_default: whether to synthesize a Metallic map by default
# - coat_weight / coat_roughness / ior: Principled BSDF physical defaults (coat is masked by smoothness)
SURFACE_PRESET_SPECS = {
    "AUTO": {
        "label": "Auto Detect",
        "roughness_min": 0.22, "roughness_max": 0.85,
        "delight_strength": 0.65, "shadow_removal": 0.55, "specular_removal": 0.60,
        "crevice_depth": 0.55, "normal_strength": 1.25, "displacement_scale": 0.025,
        "height_polarity": "AUTO_GROUT", "edge_wear_sign": 0.0, "metallic_default": False,
        "coat_weight": 0.0, "coat_roughness": 0.06, "ior": 1.50,
    },
    "CERAMIC_TILE": {
        "label": "Ceramic Tile & Glaze",
        "roughness_min": 0.08, "roughness_max": 0.88,
        "delight_strength": 0.72, "shadow_removal": 0.65, "specular_removal": 0.80,
        "crevice_depth": 0.80, "normal_strength": 1.35, "displacement_scale": 0.024,
        "height_polarity": "AUTO_GROUT", "edge_wear_sign": -0.35, "metallic_default": False,
        "coat_weight": 0.55, "coat_roughness": 0.04, "ior": 1.52,
    },
    "BRICK_STONE": {
        "label": "Brick, Masonry & Stone",
        "roughness_min": 0.50, "roughness_max": 0.94,
        "delight_strength": 0.68, "shadow_removal": 0.62, "specular_removal": 0.35,
        "crevice_depth": 0.78, "normal_strength": 1.55, "displacement_scale": 0.040,
        "height_polarity": "AUTO_GROUT", "edge_wear_sign": 0.60, "metallic_default": False,
        "coat_weight": 0.0, "coat_roughness": 0.12, "ior": 1.52,
    },
    "WOOD": {
        "label": "Wood & Planks",
        "roughness_min": 0.28, "roughness_max": 0.82,
        "delight_strength": 0.62, "shadow_removal": 0.52, "specular_removal": 0.55,
        "crevice_depth": 0.50, "normal_strength": 1.15, "displacement_scale": 0.018,
        "height_polarity": "DARK_LOW", "edge_wear_sign": -0.35, "metallic_default": False,
        "coat_weight": 0.10, "coat_roughness": 0.22, "ior": 1.50,
    },
    "FABRIC": {
        "label": "Fabric & Weave",
        "roughness_min": 0.72, "roughness_max": 0.97,
        "delight_strength": 0.58, "shadow_removal": 0.45, "specular_removal": 0.20,
        "crevice_depth": 0.35, "normal_strength": 1.05, "displacement_scale": 0.012,
        "height_polarity": "DARK_LOW", "edge_wear_sign": 0.20, "metallic_default": False,
        "coat_weight": 0.0, "coat_roughness": 0.20, "ior": 1.48,
    },
    "CONCRETE_PLASTER": {
        "label": "Concrete & Plaster",
        "roughness_min": 0.58, "roughness_max": 0.94,
        "delight_strength": 0.70, "shadow_removal": 0.54, "specular_removal": 0.28,
        "crevice_depth": 0.48, "normal_strength": 1.20, "displacement_scale": 0.022,
        "height_polarity": "DARK_LOW", "edge_wear_sign": 0.50, "metallic_default": False,
        "coat_weight": 0.0, "coat_roughness": 0.15, "ior": 1.50,
    },
    "METAL": {
        "label": "Metal & Patina",
        "roughness_min": 0.14, "roughness_max": 0.78,
        "delight_strength": 0.55, "shadow_removal": 0.42, "specular_removal": 0.30,
        "crevice_depth": 0.45, "normal_strength": 1.10, "displacement_scale": 0.014,
        "height_polarity": "DARK_LOW", "edge_wear_sign": -0.75, "metallic_default": True,
        "coat_weight": 0.0, "coat_roughness": 0.08, "ior": 1.50,
    },
    "LEATHER": {
        "label": "Leather & Hide",
        "roughness_min": 0.32, "roughness_max": 0.78,
        "delight_strength": 0.62, "shadow_removal": 0.48, "specular_removal": 0.60,
        "crevice_depth": 0.52, "normal_strength": 1.15, "displacement_scale": 0.016,
        "height_polarity": "DARK_LOW", "edge_wear_sign": -0.55, "metallic_default": False,
        "coat_weight": 0.12, "coat_roughness": 0.30, "ior": 1.50,
    },
    "ORGANIC": {
        "label": "Bark, Soil & Organic",
        "roughness_min": 0.52, "roughness_max": 0.95,
        "delight_strength": 0.65, "shadow_removal": 0.55, "specular_removal": 0.32,
        "crevice_depth": 0.60, "normal_strength": 1.45, "displacement_scale": 0.032,
        "height_polarity": "DARK_LOW", "edge_wear_sign": 0.30, "metallic_default": False,
        "coat_weight": 0.0, "coat_roughness": 0.15, "ior": 1.48,
    },
}

from . import read_only as _read_only  # noqa: E402
SURFACE_PRESET_SPECS = _read_only.frozen(SURFACE_PRESET_SPECS)

IMAGE_TO_PBR_SCHEMA = obj({
    "operation": enum(IMAGE_TO_PBR_OPS, "GENERATE"),
    "filepath": nullable(text(512)),
    "image_name": nullable(text(64)),
    "workspace_root": nullable(text(512)),
    "material_name": nullable(text(64)),
    "slot_index": integer(-1, 31, -1),
    "surface_type": enum(SURFACE_PRESETS, "AUTO"),
    "resolution": integer(0, 4096, 1024),
    "delight_strength": nullable(number(0.0, 1.0)),
    "shadow_removal": nullable(number(0.0, 1.0)),
    "specular_removal": nullable(number(0.0, 1.0)),
    "height_contrast": number(0.1, 3.0, 1.0),
    "height_detail": number(0.0, 1.0, 0.55),
    "crevice_depth": nullable(number(0.0, 1.0)),
    "invert_height": boolean(False),
    "normal_strength": nullable(number(0.0, 5.0)),
    "normal_format": enum(NORMAL_FORMATS, "OPENGL"),
    "roughness_base": nullable(number(0.0, 1.0)),
    "roughness_contrast": number(0.1, 3.0, 1.0),
    "roughness_invert": boolean(False),
    "ao_strength": number(0.0, 2.0, 1.0),
    "ao_in_albedo": nullable(number(0.0, 0.5)),
    "generate_metallic": nullable(boolean(False)),
    "make_seamless": boolean(False),
    "seamless_mode": nullable(enum(SEAMLESS_MODES, "OFF")),
    "seamless_blend": number(0.05, 0.45, 0.20),
    "seamless_align": boolean(True),
    "seamless_match_sides": boolean(True),
    "seamless_softness": number(0.0, 1.0, 0.35),
    "seamless_follow_detail": number(0.0, 1.0, 0.65),
    "seamless_seed": integer(0, 999999, 0),
    "stamp_density": number(0.0, 1.0, 0.60),
    "stamp_hardness": number(0.0, 1.0, 0.55),
    "stamp_scatter": number(0.0, 1.0, 0.50),
    "stamp_ragged": number(0.0, 1.0, 0.55),
    "stamp_rotate": boolean(True),
    "quad_corners": nullable(array(array(number(-0.5, 1.5), 2, 2), 4, 4)),
    "edge_bends": nullable(obj({
        "top": array(array(number(-1.0, 1.0), 3, 3), 0, 15, []),
        "right": array(array(number(-1.0, 1.0), 3, 3), 0, 15, []),
        "bottom": array(array(number(-1.0, 1.0), 3, 3), 0, 15, []),
        "left": array(array(number(-1.0, 1.0), 3, 3), 0, 15, []),
    })),
    "aspect_mode": enum(ASPECT_MODES, "AUTO"),
    "output_aspect": number(0.125, 8.0, 1.0),
    "displacement_mode": enum(DISPLACEMENT_MODES, "DISPLACEMENT"),
    "displacement_scale": nullable(number(0.0, 0.25)),
    "uv_scale": array(number(0.01, 100.0), 2, 2, [1.0, 1.0]),
    "auto_uv": boolean(True),
    "pack_images": boolean(True),
    "detail_grain_strength": number(0.0, 1.0, 0.0),
    "detail_grain_scale": number(0.25, 100.0, 8.0),
    "toksvig_mips": boolean(False),
    "trace_contours": boolean(False),
}, required=("operation",))

IMAGE_TO_PBR_SCHEMAS = {"image_to_pbr": IMAGE_TO_PBR_SCHEMA}
IMAGE_TO_PBR_CREATE_KINDS = frozenset()
IMAGE_TO_PBR_SCENE_KINDS = frozenset()
IMAGE_TO_PBR_MUTATIONS = {
    "image_to_pbr": ("object", "mesh", "materials", "images"),
}
IMAGE_TO_PBR_GEOMETRY_KEEPS = frozenset({"image_to_pbr"})
IMAGE_TO_PBR_NOTES = {
    "image_to_pbr": (
        "image_to_pbr: converts a single surface photo (or perspective 4-corner/curved-edge quad crop) locally into "
        "a complete 5-map PBR material — delighted Base Color (shadows/glare removed), Roughness, Tangent Normal, "
        "Height/Displacement, and Ambient Occlusion (plus optional Metallic and Off/Stitch/Stamp Seamless Tiling) — "
        "and wires it onto the target mesh with Principled BSDF, Displacement, or Parallax Occlusion Mapping (POM)."
    ),
}


def resolved_pbr_params(params, surface_override=None):
    """Merge explicit user overrides onto a surface preset's physical defaults (pure Python)."""
    req_surface = str(params.get("surface_type") or "AUTO").upper()
    if req_surface not in SURFACE_PRESET_SPECS:
        req_surface = "AUTO"
    eff_surface = str(surface_override or req_surface).upper()
    if eff_surface not in SURFACE_PRESET_SPECS:
        eff_surface = "AUTO"
    spec = SURFACE_PRESET_SPECS[eff_surface]

    def _pick(key, fallback):
        val = params.get(key)
        return float(val) if val is not None else float(fallback)

    r_min, r_max = float(spec["roughness_min"]), float(spec["roughness_max"])
    r_mid = 0.5 * (r_min + r_max)
    if params.get("roughness_base") is not None:
        mid = max(0.04, min(0.96, float(params["roughness_base"])))
        half = min(0.5 * (r_max - r_min), max(0.02, mid - 0.02), max(0.02, 0.99 - mid))
        r_min = max(0.02, mid - half)
        r_max = min(0.99, mid + half)
        r_mid = mid

    gen_metal = params.get("generate_metallic")
    gen_metal = bool(spec["metallic_default"]) if gen_metal is None else bool(gen_metal)

    disp_mode = str(params.get("displacement_mode") or "DISPLACEMENT").upper()
    if disp_mode not in DISPLACEMENT_MODES:
        disp_mode = "DISPLACEMENT"
    # Physically avoid double-darkening direct light in Cycles Displacement mode unless explicitly requested.
    default_ao_albedo = 0.0 if disp_mode == "DISPLACEMENT" else 0.10
    ao_in_albedo = _pick("ao_in_albedo", default_ao_albedo)

    uv_sc = params.get("uv_scale") or [1.0, 1.0]
    raw_smode = params.get("seamless_mode")
    if raw_smode is not None and str(raw_smode).strip().upper() in SEAMLESS_MODES:
        smode = str(raw_smode).strip().upper()
    else:
        smode = "STITCH" if bool(params.get("make_seamless", False)) else "OFF"
    mk_seamless = smode != "OFF"
    return {
        "requested_surface": req_surface,
        "surface_type": eff_surface,
        "resolution": int(params.get("resolution", 1024)),
        "delight_strength": _pick("delight_strength", spec["delight_strength"]),
        "shadow_removal": _pick("shadow_removal", spec["shadow_removal"]),
        "specular_removal": _pick("specular_removal", spec["specular_removal"]),
        "height_contrast": float(params.get("height_contrast", 1.0)),
        "height_detail": float(params.get("height_detail", 0.55)),
        "crevice_depth": _pick("crevice_depth", spec["crevice_depth"]),
        "invert_height": bool(params.get("invert_height", False)),
        "height_polarity": str(spec["height_polarity"]),
        "edge_wear_sign": float(spec["edge_wear_sign"]),
        "normal_strength": _pick("normal_strength", spec["normal_strength"]),
        "normal_format": str(params.get("normal_format") or "OPENGL").upper(),
        "roughness_min": r_min,
        "roughness_max": r_max,
        "roughness_base": r_mid,
        "roughness_contrast": float(params.get("roughness_contrast", 1.0)),
        "roughness_invert": bool(params.get("roughness_invert", False)),
        "ao_strength": float(params.get("ao_strength", 1.0)),
        "ao_in_albedo": ao_in_albedo,
        "generate_metallic": gen_metal,
        "make_seamless": mk_seamless,
        "seamless_mode": smode,
        "seamless_blend": float(params.get("seamless_blend", params.get("seamless_overlap", 0.20))),
        "seamless_align": bool(params.get("seamless_align", True)),
        "seamless_match_sides": bool(params.get("seamless_match_sides", True)),
        "seamless_softness": float(params.get("seamless_softness", 0.35)),
        "seamless_follow_detail": float(params.get("seamless_follow_detail", 0.65)),
        "seamless_seed": int(params.get("seamless_seed", 0)),
        "stamp_density": float(params.get("stamp_density", 0.60)),
        "stamp_hardness": float(params.get("stamp_hardness", 0.55)),
        "stamp_scatter": float(params.get("stamp_scatter", 0.50)),
        "stamp_ragged": float(params.get("stamp_ragged", 0.55)),
        "stamp_rotate": bool(params.get("stamp_rotate", True)),
        "quad_corners": params.get("quad_corners"),
        "edge_bends": params.get("edge_bends"),
        "aspect_mode": str(params.get("aspect_mode") or "AUTO").upper(),
        "output_aspect": float(params.get("output_aspect", 1.0)),
        "displacement_mode": disp_mode,
        "displacement_scale": _pick("displacement_scale", spec["displacement_scale"]),
        "coat_weight": float(spec["coat_weight"]),
        "coat_roughness": float(spec["coat_roughness"]),
        "ior": float(spec["ior"]),
        "uv_scale": [float(uv_sc[0]), float(uv_sc[1])],
        "auto_uv": bool(params.get("auto_uv", True)),
        "pack_images": bool(params.get("pack_images", True)),
        "detail_grain_strength": float(params.get("detail_grain_strength", 0.0)),
        "detail_grain_scale": float(params.get("detail_grain_scale", 8.0)),
        "toksvig_mips": bool(params.get("toksvig_mips", False)),
        "trace_contours": bool(params.get("trace_contours", False)),
    }


def image_to_pbr_spec_rules():
    def _canon(result, raw):
        p = result["parameters"]
        op = str(p.get("operation") or "GENERATE").upper()
        if op == "GENERATE" and not p.get("filepath") and not p.get("image_name"):
            raise ValueError("image_to_pbr GENERATE requires filepath or image_name")
        if p.get("resolution", 0) not in (0,) and int(p["resolution"]) < 64:
            raise ValueError("image_to_pbr resolution must be 0 (native) or in 64..4096")
        # For RETUNE, strip schema-injected defaults the caller did not pass so tuned recipe values persist.
        if op == "RETUNE" and isinstance(raw, dict) and isinstance(raw.get("parameters"), dict):
            raw_p = raw["parameters"]
            for k in list(p.keys()):
                if k != "operation" and k not in raw_p:
                    p.pop(k, None)
    return {"image_to_pbr": _canon}


def image_to_pbr_references(_operation):
    return []


def image_to_pbr_work_counts(_kind, _params, base_counts):
    return int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
