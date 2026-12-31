# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared constants, socket tables, and linear/sRGB math for Angelo's Cross-Engine Material IR (NO_NUMPY_OK)."""

import math

MAX_GRAPH_DEPTH = 48

BSDF_SOCKETS = {
    "base_color": ("Base Color", "color4", "linear"),
    "roughness": ("Roughness", "float", "data"),
    "metallic": ("Metallic", "float", "data"),
    "ior": ("IOR", "float", "data"),
    "specular_ior_level": ("Specular IOR Level", "float", "data"),
    "specular_tint": ("Specular Tint", "color4", "linear"),
    "specular_anisotropy": ("Anisotropic", "float", "data"),
    "specular_anisotropy_rotation": ("Anisotropic Rotation", "float", "data"),
    "coat_weight": ("Coat Weight", "float", "data"),
    "coat_roughness": ("Coat Roughness", "float", "data"),
    "coat_ior": ("Coat IOR", "float", "data"),
    "coat_tint": ("Coat Tint", "color4", "linear"),
    "sheen_weight": ("Sheen Weight", "float", "data"),
    "sheen_roughness": ("Sheen Roughness", "float", "data"),
    "sheen_tint": ("Sheen Tint", "color4", "linear"),
    "transmission_weight": ("Transmission Weight", "float", "data"),
    "subsurface_weight": ("Subsurface Weight", "float", "data"),
    "subsurface_radius": ("Subsurface Scale", "float", "data"),
    "thin_film_thickness": ("Thin Film Thickness", "float", "data"),
    "thin_film_ior": ("Thin Film IOR", "float", "data"),
    "emission_color": ("Emission Color", "color4", "linear"),
    "emission_strength": ("Emission Strength", "float", "data"),
    "alpha": ("Alpha", "float", "data"),
    "geometry_thin_walled": ("Thin Wall", "bool", "data"),
}

GRAPH_SOCKETS = (
    ("base_color", "Base Color", "color3"),
    ("roughness", "Roughness", "float"),
    ("metallic", "Metallic", "float"),
    ("specular_anisotropy", "Anisotropic", "float"),
    ("specular_anisotropy_rotation", "Anisotropic Rotation", "float"),
    ("tangent", "Tangent", "vector3"),
    ("coat_weight", "Coat Weight", "float"),
    ("coat_roughness", "Coat Roughness", "float"),
    ("sheen_weight", "Sheen Weight", "float"),
    ("emission_color", "Emission Color", "color3"),
    ("emission_strength", "Emission Strength", "float"),
    ("alpha", "Alpha", "float"),
    ("normal", "Normal", "vector3"),
)

COMPILED_NODE_TYPES = frozenset({
    "TEX_IMAGE", "TEX_NOISE", "TEX_VORONOI", "TEX_WAVE", "TEX_CHECKER",
    "TEX_COORD", "UVMAP", "NEW_GEOMETRY", "VALUE", "RGB",
    "MATH", "VECT_MATH", "MAP_RANGE", "CLAMP", "MIX", "MIX_RGB", "VALTORGB",
    "INVERT", "HUE_SAT", "BRIGHTCONTRAST", "GAMMA", "RGBTOBW",
    "SEPXYZ", "COMBXYZ", "SEPARATE_COLOR", "COMBINE_COLOR", "SEPRGB", "COMBRGB",
    "MAPPING", "NORMAL_MAP", "BUMP", "FRESNEL", "LAYER_WEIGHT", "REROUTE",
})

BAKE_ONLY_NODE_TYPES = frozenset({
    "AMBIENT_OCCLUSION", "BEVEL", "SCRIPT", "TEX_POINTDENSITY", "TEX_IES", "TEX_SKY",
    "TEX_BRICK", "TEX_MAGIC", "TEX_MUSGRAVE", "TEX_GABOR", "CURVE_RGB", "CURVE_VEC",
    "CURVE_FLOAT", "WIREFRAME", "WAVELENGTH", "BLACKBODY", "OBJECT_INFO",
    "TEX_ANGELO_SOLID", "TEX_ANGELO_EARTH", "TEX_ANGELO_SNOW", "TEX_ANGELO_CLOTH",
    "TEX_ANGELO_SCRATCHES",
})

VIEW_DEPENDENT_NODE_TYPES = frozenset({"FRESNEL", "LAYER_WEIGHT", "LIGHT_PATH", "CAMERA"})

LIGHT_DEPENDENT_NODE_TYPES = frozenset({
    "SHADERTORGB",
    "LIGHT_EVALUATION",
    "LIGHT_INFO",
    "SHADOW_RAYCAST",
    "LIGHT_ACCUMULATION",
    "BSDF_TOON",
})

NPR_SHADER_NODE_TYPES = frozenset({
    "BSDF_DIFFUSE",
    "BSDF_GLOSSY",
    "BSDF_TOON",
    "BSDF_PRINCIPLED",
    "EMISSION",
    "ADD_SHADER",
    "MIX_SHADER",
})

OPAQUE_GROUP_PREFIXES = (
    "Angelo_POM",
    "Angelo_Weathering_Shader",
    "AngeloNPRStylized",
)


def clean_float(val, default=0.0):
    try:
        fv = float(val)
        return round(fv, 5) if math.isfinite(fv) else default
    except (TypeError, ValueError):
        return default


def clean_vec(val, size, default=0.0):
    try:
        seq = list(val)
    except TypeError:
        return [default] * size
    out = [clean_float(x, default) for x in seq[:size]]
    while len(out) < size:
        out.append(1.0 if (size == 4 and len(out) == 3) else default)
    return out


def linear_to_srgb_channel(c):
    c = max(0.0, float(c))
    if c <= 0.0031308:
        return c * 12.92
    return min(1.0, 1.055 * (c ** (1.0 / 2.4)) - 0.055)


def srgb_to_linear_channel(c):
    c = max(0.0, float(c))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(rgba):
    vals = clean_vec(rgba, 4, 0.0)
    return [
        round(linear_to_srgb_channel(vals[0]), 5),
        round(linear_to_srgb_channel(vals[1]), 5),
        round(linear_to_srgb_channel(vals[2]), 5),
        round(max(0.0, min(1.0, vals[3])), 5),
    ]
