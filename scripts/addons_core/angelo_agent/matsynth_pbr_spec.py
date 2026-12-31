# SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MPL-2.0
"""Pure-Python catalog, node contracts & offline metadata for native Matsynth PBR shaders (NO_NUMPY_OK).

Covers all 4 native infinite-resolution zero-binding shader nodes across EEVEE Next (BSL),
Cycles SVM (CPU/Metal/CUDA/HIP/oneAPI), and Cycles OSL:
- ``ShaderNodeTexAngeloSolid`` (27 solids, Finished/Sawn/Broken faces, burn/wet/wear)
- ``ShaderNodeTexAngeloEarth`` (6 soils with pebbles, mud cracks, roots, moss & water film)
- ``ShaderNodeTexAngeloSnow``  (7 optical snow/glacial ice presets + rest-space chromatic glints)
- ``ShaderNodeTexAngeloCloth`` (28 woven/knitted fabrics, 5 piles, 4 hides)
"""

from .action_schema_types import COLOR, enum, number, vector

MATSYNTH_NODE_BL_IDNAMES = (
    "ShaderNodeTexAngeloSolid",
    "ShaderNodeTexAngeloEarth",
    "ShaderNodeTexAngeloSnow",
    "ShaderNodeTexAngeloCloth",
)

MATSYNTH_NODE_TYPES = frozenset({
    "TEX_ANGELO_SOLID",
    "TEX_ANGELO_EARTH",
    "TEX_ANGELO_SNOW",
    "TEX_ANGELO_CLOTH",
})

SOLID_MATTER_ENUM = (
    "PINE", "OAK", "MAPLE", "PAINTED_WOOD", "PRIMER_WOOD", "OSB", "DRYWALL",
    "BRICK", "CINDER", "CONCRETE", "ASPHALT_ROOF", "GLASS", "INSULATION",
    "VINYL", "POLYPROPYLENE", "ACRYLIC", "LIMESTONE", "GRANITE", "MARBLE",
    "STEEL", "COPPER", "BRASS", "IRON", "PLASTER", "CERAMIC", "SLATE", "FLOORBOARD",
)
SOLID_FACE_MODES = ("FINISHED", "SAWN", "BROKEN")

EARTH_TYPE_ENUM = ("FOREST", "LOAM", "GARDEN", "CLAY", "SANDY", "CHALK")

SNOW_PRESET_ENUM = (
    "CUSTOM", "POWDER", "PACKED", "WINDBLOWN", "GROOMED", "BROKEN", "SLUSH", "GLACIAL_ICE",
)

CLOTH_FAMILY_ENUM = ("WOVEN_KNIT", "PILE", "HIDE")

CLOTH_PRESET_NAMES = (
    "HARRIS_TWEED", "DONEGAL_TWEED", "HERRINGBONE_TWEED", "LINEN", "CANVAS",
    "MELTON_WOOL", "FELT", "SATIN", "BASKET_WOOL", "JERSEY_KNIT",
    "STOCKINETTE_KNIT", "RIB_KNIT", "CABLE_KNIT", "FAIR_ISLE_KNIT", "MOHAIR_KNIT",
    "BURLAP", "RAW_SILK", "CHARMEUSE_SILK", "BROCADE", "TAFFETA",
    "RAW_DENIM", "WORN_DENIM", "CORDUROY", "SILK_VELVET", "PLUSH_VELOUR",
    "FISHNET_LACE", "CHAINMAIL_STEEL", "CHAINMAIL_GOLD",
)
PILE_PRESET_NAMES = ("VELVET", "VELOUR", "TOWEL", "FLEECE", "PLUSH")
HIDE_PRESET_NAMES = ("LEATHER", "OLD_LEATHER", "SUEDE", "VINYL")

# Infinite-zoom Matsynth presets added directly to ``material_pbr_preset`` (zero new top-level verbs).
MATSYNTH_PBR_PRESETS = {
    "ANGELO_PINE": {
        "label": "Angelo_Pine", "node": "ShaderNodeTexAngeloSolid",
        "matter": "PINE", "face_mode": "FINISHED", "color": (0.62, 0.41, 0.21, 1.0),
        "roughness": 0.72, "metallic": 0.0,
    },
    "ANGELO_OAK": {
        "label": "Angelo_Oak", "node": "ShaderNodeTexAngeloSolid",
        "matter": "OAK", "face_mode": "FINISHED", "color": (0.40, 0.23, 0.11, 1.0),
        "roughness": 0.34, "metallic": 0.0,
    },
    "ANGELO_MAPLE": {
        "label": "Angelo_Maple", "node": "ShaderNodeTexAngeloSolid",
        "matter": "MAPLE", "face_mode": "FINISHED", "color": (0.56, 0.38, 0.22, 1.0),
        "roughness": 0.30, "metallic": 0.0,
    },
    "ANGELO_BRICK": {
        "label": "Angelo_Brick", "node": "ShaderNodeTexAngeloSolid",
        "matter": "BRICK", "face_mode": "FINISHED", "color": (0.34, 0.11, 0.065, 1.0),
        "roughness": 0.84, "metallic": 0.0,
    },
    "ANGELO_CONCRETE": {
        "label": "Angelo_Concrete", "node": "ShaderNodeTexAngeloSolid",
        "matter": "CONCRETE", "face_mode": "FINISHED", "color": (0.36, 0.35, 0.33, 1.0),
        "roughness": 0.85, "metallic": 0.0,
    },
    "ANGELO_GRANITE": {
        "label": "Angelo_Granite", "node": "ShaderNodeTexAngeloSolid",
        "matter": "GRANITE", "face_mode": "FINISHED", "color": (0.42, 0.40, 0.39, 1.0),
        "roughness": 0.22, "metallic": 0.0,
    },
    "ANGELO_MARBLE": {
        "label": "Angelo_Marble", "node": "ShaderNodeTexAngeloSolid",
        "matter": "MARBLE", "face_mode": "FINISHED", "color": (0.78, 0.77, 0.75, 1.0),
        "roughness": 0.16, "metallic": 0.0,
    },
    "ANGELO_SLATE": {
        "label": "Angelo_Slate", "node": "ShaderNodeTexAngeloSolid",
        "matter": "SLATE", "face_mode": "FINISHED", "color": (0.11, 0.12, 0.14, 1.0),
        "roughness": 0.78, "metallic": 0.0,
    },
    "ANGELO_STEEL": {
        "label": "Angelo_Steel", "node": "ShaderNodeTexAngeloSolid",
        "matter": "STEEL", "face_mode": "FINISHED", "color": (0.62, 0.63, 0.65, 1.0),
        "roughness": 0.24, "metallic": 1.0,
    },
    "ANGELO_RUSTED_IRON": {
        "label": "Angelo_RustedIron", "node": "ShaderNodeTexAngeloSolid",
        "matter": "IRON", "face_mode": "FINISHED", "color": (0.32, 0.18, 0.12, 1.0),
        "roughness": 0.65, "metallic": 0.6,
    },
    "ANGELO_FLOORBOARD": {
        "label": "Angelo_Floorboard", "node": "ShaderNodeTexAngeloSolid",
        "matter": "FLOORBOARD", "face_mode": "FINISHED", "color": (0.46, 0.28, 0.14, 1.0),
        "roughness": 0.38, "metallic": 0.0,
    },
    "ANGELO_FOREST_SOIL": {
        "label": "Angelo_ForestSoil", "node": "ShaderNodeTexAngeloEarth",
        "earth_type": "FOREST", "color": (0.10, 0.06, 0.03, 1.0),
        "roughness": 0.90, "metallic": 0.0,
    },
    "ANGELO_CLAY_SOIL": {
        "label": "Angelo_ClaySoil", "node": "ShaderNodeTexAngeloEarth",
        "earth_type": "CLAY", "color": (0.22, 0.10, 0.05, 1.0),
        "roughness": 0.88, "metallic": 0.0,
    },
    "ANGELO_SNOW_POWDER": {
        "label": "Angelo_SnowPowder", "node": "ShaderNodeTexAngeloSnow",
        "snow_preset": "POWDER", "color": (0.93, 0.96, 0.98, 1.0),
        "roughness": 0.48, "metallic": 0.0, "sss_weight": 0.65,
    },
    "ANGELO_SNOW_PACKED": {
        "label": "Angelo_SnowPacked", "node": "ShaderNodeTexAngeloSnow",
        "snow_preset": "PACKED", "color": (0.88, 0.93, 0.97, 1.0),
        "roughness": 0.72, "metallic": 0.0, "sss_weight": 0.55,
    },
    "ANGELO_GLACIAL_ICE": {
        "label": "Angelo_GlacialIce", "node": "ShaderNodeTexAngeloSnow",
        "snow_preset": "GLACIAL_ICE", "color": (0.64, 0.84, 0.94, 1.0),
        "roughness": 0.08, "metallic": 0.0, "sss_weight": 0.35,
    },
    "ANGELO_LINEN": {
        "label": "Angelo_Linen", "node": "ShaderNodeTexAngeloCloth",
        "cloth_family": "WOVEN_KNIT", "cloth_preset": 3, "color": (0.52, 0.45, 0.33, 1.0),
        "roughness": 0.88, "metallic": 0.0, "sheen_weight": 0.35,
    },
    "ANGELO_DENIM": {
        "label": "Angelo_Denim", "node": "ShaderNodeTexAngeloCloth",
        "cloth_family": "WOVEN_KNIT", "cloth_preset": 20, "color": (0.07, 0.11, 0.22, 1.0),
        "roughness": 0.86, "metallic": 0.0, "sheen_weight": 0.25,
    },
    "ANGELO_CABLE_KNIT": {
        "label": "Angelo_CableKnit", "node": "ShaderNodeTexAngeloCloth",
        "cloth_family": "WOVEN_KNIT", "cloth_preset": 12, "color": (0.60, 0.52, 0.38, 1.0),
        "roughness": 0.90, "metallic": 0.0, "sheen_weight": 0.50,
    },
    "ANGELO_FAIR_ISLE": {
        "label": "Angelo_FairIsle", "node": "ShaderNodeTexAngeloCloth",
        "cloth_family": "WOVEN_KNIT", "cloth_preset": 13, "color": (0.28, 0.26, 0.26, 1.0),
        "roughness": 0.90, "metallic": 0.0, "sheen_weight": 0.45,
    },
    "ANGELO_VELVET": {
        "label": "Angelo_Velvet", "node": "ShaderNodeTexAngeloCloth",
        "cloth_family": "PILE", "cloth_preset": 0, "color": (0.18, 0.04, 0.08, 1.0),
        "roughness": 0.55, "metallic": 0.0, "sheen_weight": 0.95,
    },
    "ANGELO_OLD_LEATHER": {
        "label": "Angelo_OldLeather", "node": "ShaderNodeTexAngeloCloth",
        "cloth_family": "HIDE", "cloth_preset": 1, "color": (0.24, 0.13, 0.07, 1.0),
        "roughness": 0.48, "metallic": 0.0, "coat_weight": 0.12,
    },
}

# Typed shader node specs for ``action_node_types.SHADER_NODE_TYPES``.
MATSYNTH_SHADER_NODE_TYPES = {
    "TEX_ANGELO_SOLID": (
        "ShaderNodeTexAngeloSolid",
        {
            "Vector": vector([0, 0, 0]), "Normal": vector([0, 0, 1]),
            "Tint": COLOR, "Half Size": vector([0.25, 0.25, 0.05]),
            "Scale": number(0.001, 1000, 1.0), "Seed": number(0, 10000, 1.0),
            "Burn": number(0, 1, 0.0), "Wet": number(0, 1, 0.0),
            "Wear": number(0, 1, 0.0), "Min Footprint": number(0.00001, 0.1, 0.00012),
        },
        {"matter": enum(SOLID_MATTER_ENUM, "PINE"), "face_mode": enum(SOLID_FACE_MODES, "FINISHED")},
        ["Color", "Normal", "Roughness", "Height", "Metallic"],
    ),
    "TEX_ANGELO_EARTH": (
        "ShaderNodeTexAngeloEarth",
        {
            "Vector": vector([0, 0, 0]), "Normal": vector([0, 0, 1]),
            "Scale": number(0.001, 1000, 1.0), "Depth": number(0, 5, 0.0),
            "Loose": number(0, 10, 0.0), "Saturation": number(0, 1, 0.15),
            "Water Film": number(0, 0.2, 0.0), "Wear": number(0, 1, 0.0),
            "Cover": number(0, 1, 0.25), "Min Footprint": number(0.00001, 0.1, 0.00025),
        },
        {"earth_type": enum(EARTH_TYPE_ENUM, "FOREST")},
        ["Color", "Normal", "Roughness", "Height"],
    ),
    "TEX_ANGELO_SNOW": (
        "ShaderNodeTexAngeloSnow",
        {
            "Vector": vector([0, 0, 0]), "Normal": vector([0, 0, 1]),
            "Under Color": COLOR, "Scale": number(0.001, 1000, 1.0),
            "Density": number(40, 917, 180.0), "Grain Size": number(0.00002, 0.005, 0.00025),
            "Broken": number(0, 1, 0.0), "Groomed": number(0, 1, 0.0),
            "Wind": number(0, 1, 0.25), "Wind Angle": number(-6.2832, 6.2832, 0.0),
            "Wetness": number(0, 1, 0.0), "Thickness": number(0, 5, 0.35),
            "Glint Scale": number(0.05, 20, 1.0), "Min Footprint": number(0.00001, 0.1, 0.00025),
        },
        {"snow_preset": enum(SNOW_PRESET_ENUM, "CUSTOM")},
        [
            "Color", "Normal", "Roughness", "Height", "Subsurface Reach",
            "Glint Normal", "Glint Mask", "Glint Color", "Glint Roughness",
        ],
    ),
    "TEX_ANGELO_CLOTH": (
        "ShaderNodeTexAngeloCloth",
        {
            "Vector": vector([0, 0, 0]), "Normal": vector([0, 0, 1]),
            "Tint": COLOR, "Tint Strength": number(0, 1, 0.0),
            "Scale": number(0.001, 1000, 1.0), "Seed": number(0, 10000, 1.0),
            "Width": number(0.05, 10, 0.65), "Wear": number(0, 1, 0.0),
            "Rip": number(0, 1, 0.0), "Min Footprint": number(0.00001, 0.1, 0.00005),
        },
        {"cloth_family": enum(CLOTH_FAMILY_ENUM, "WOVEN_KNIT")},
        ["Color", "Normal", "Roughness", "Height", "Metallic", "Alpha", "Tangent"],
    ),
}

# Offline fallback descriptors for ``v330_tools_registry._OFFLINE_NODES`` (NO_NUMPY_OK).
MATSYNTH_OFFLINE_NODES = {
    "ShaderNodeTexAngeloSolid": (
        "Angelo Solid PBR", "SHADER",
        [
            ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False),
            ("Normal", "Normal", "VECTOR", [0.0, 0.0, 1.0], False),
            ("Tint", "Tint", "RGBA", [0.62, 0.34, 0.24, 1.0], False),
            ("Scale", "Scale", "VALUE", 1.0, False),
            ("Burn", "Burn", "VALUE", 0.0, False),
            ("Wet", "Wet", "VALUE", 0.0, False),
            ("Wear", "Wear", "VALUE", 0.0, False),
        ],
        [
            ("Color", "Color", "RGBA"), ("Normal", "Normal", "VECTOR"),
            ("Roughness", "Roughness", "VALUE"), ("Height", "Height", "VALUE"),
            ("Metallic", "Metallic", "VALUE"),
        ],
        [
            ("matter", "ENUM", "PINE", list(SOLID_MATTER_ENUM)),
            ("face_mode", "ENUM", "FINISHED", list(SOLID_FACE_MODES)),
        ],
    ),
    "ShaderNodeTexAngeloEarth": (
        "Angelo Earth PBR", "SHADER",
        [
            ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False),
            ("Normal", "Normal", "VECTOR", [0.0, 0.0, 1.0], False),
            ("Scale", "Scale", "VALUE", 1.0, False),
            ("Saturation", "Saturation", "VALUE", 0.15, False),
            ("Water Film", "Water Film", "VALUE", 0.0, False),
            ("Wear", "Wear", "VALUE", 0.0, False),
            ("Cover", "Cover", "VALUE", 0.25, False),
        ],
        [
            ("Color", "Color", "RGBA"), ("Normal", "Normal", "VECTOR"),
            ("Roughness", "Roughness", "VALUE"), ("Height", "Height", "VALUE"),
        ],
        [("earth_type", "ENUM", "FOREST", list(EARTH_TYPE_ENUM))],
    ),
    "ShaderNodeTexAngeloSnow": (
        "Angelo Snow PBR", "SHADER",
        [
            ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False),
            ("Normal", "Normal", "VECTOR", [0.0, 0.0, 1.0], False),
            ("Scale", "Scale", "VALUE", 1.0, False),
            ("Density", "Density", "VALUE", 180.0, False),
            ("Wind", "Wind", "VALUE", 0.25, False),
            ("Wetness", "Wetness", "VALUE", 0.0, False),
            ("Thickness", "Thickness", "VALUE", 0.35, False),
            ("Glint Scale", "Glint Scale", "VALUE", 1.0, False),
        ],
        [
            ("Color", "Color", "RGBA"), ("Normal", "Normal", "VECTOR"),
            ("Roughness", "Roughness", "VALUE"), ("Height", "Height", "VALUE"),
            ("Subsurface Reach", "Subsurface Reach", "VECTOR"),
            ("Glint Normal", "Glint Normal", "VECTOR"), ("Glint Mask", "Glint Mask", "VALUE"),
            ("Glint Color", "Glint Color", "RGBA"), ("Glint Roughness", "Glint Roughness", "VALUE"),
        ],
        [("snow_preset", "ENUM", "CUSTOM", list(SNOW_PRESET_ENUM))],
    ),
    "ShaderNodeTexAngeloCloth": (
        "Angelo Cloth PBR", "SHADER",
        [
            ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False),
            ("Normal", "Normal", "VECTOR", [0.0, 0.0, 1.0], False),
            ("Tint", "Tint", "RGBA", [1.0, 1.0, 1.0, 1.0], False),
            ("Tint Strength", "Tint Strength", "VALUE", 0.0, False),
            ("Scale", "Scale", "VALUE", 1.0, False),
            ("Wear", "Wear", "VALUE", 0.0, False),
            ("Rip", "Rip", "VALUE", 0.0, False),
        ],
        [
            ("Color", "Color", "RGBA"), ("Normal", "Normal", "VECTOR"),
            ("Roughness", "Roughness", "VALUE"), ("Height", "Height", "VALUE"),
            ("Metallic", "Metallic", "VALUE"), ("Alpha", "Alpha", "VALUE"),
            ("Tangent", "Tangent", "VECTOR"),
        ],
        [("cloth_family", "ENUM", "WOVEN_KNIT", list(CLOTH_FAMILY_ENUM))],
    ),
}


def resolve_matsynth_preset_spec(preset_name):
    """Return Matsynth descriptor dict if ``preset_name`` is a native Matsynth preset, else None."""
    return MATSYNTH_PBR_PRESETS.get(str(preset_name or "").upper())


def matsynth_catalog_summary():
    """Return deterministic catalog counts for tests, readiness probes & discovery."""
    return {
        "solids": len(SOLID_MATTER_ENUM),
        "earths": len(EARTH_TYPE_ENUM),
        "snow_presets": len(SNOW_PRESET_ENUM) - 1,
        "cloths": len(CLOTH_PRESET_NAMES),
        "piles": len(PILE_PRESET_NAMES),
        "hides": len(HIDE_PRESET_NAMES),
        "total_variants": (
            len(SOLID_MATTER_ENUM) + len(EARTH_TYPE_ENUM) + (len(SNOW_PRESET_ENUM) - 1)
            + len(CLOTH_PRESET_NAMES) + len(PILE_PRESET_NAMES) + len(HIDE_PRESET_NAMES)
        ),
        "pbr_presets": len(MATSYNTH_PBR_PRESETS),
        "nodes": list(MATSYNTH_NODE_BL_IDNAMES),
    }
