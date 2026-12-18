# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts & physical optical presets for OpenPBR Surface, MaterialX .mtlx I/O, and POM (NO_NUMPY_OK)."""

from .action_schema_types import (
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

OPENPBR_PROP = "angelo_openpbr_v1"
POM_GROUP_PREFIX = "Angelo_POM_Group"

OPENPBR_DEFAULTS = {
    "base_weight": 1.0,
    "base_color": [0.80, 0.80, 0.80, 1.0],
    "base_diffuse_roughness": 0.0,
    "base_metalness": 0.0,
    "specular_weight": 1.0,
    "specular_color": [1.0, 1.0, 1.0, 1.0],
    "specular_roughness": 0.30,
    "specular_ior": 1.50,
    "specular_anisotropy": 0.0,
    "transmission_weight": 0.0,
    "transmission_dispersion_scale": 0.0,
    "transmission_dispersion_abbe_number": 20.0,
    "subsurface_weight": 0.0,
    "subsurface_radius": 0.02,
    "coat_weight": 0.0,
    "coat_color": [1.0, 1.0, 1.0, 1.0],
    "coat_roughness": 0.05,
    "coat_ior": 1.50,
    "fuzz_weight": 0.0,
    "fuzz_color": [1.0, 1.0, 1.0, 1.0],
    "fuzz_roughness": 0.50,
    "thin_film_thickness": 0.0,
    "thin_film_ior": 1.50,
    "emission_luminance": 0.0,
    "emission_color": [1.0, 1.0, 1.0, 1.0],
    "geometry_opacity": 1.0,
    "geometry_thin_walled": False,
}

OPENPBR_PRESETS = {
    "CUSTOM": {},
    "ANIME_SKIN_SSS": {
        "base_color": [0.96, 0.77, 0.67, 1.0],
        "base_diffuse_roughness": 0.25,
        "specular_roughness": 0.42,
        "specular_ior": 1.38,
        "subsurface_weight": 0.45,
        "subsurface_radius": 0.015,
    },
    "SATIN_KIMONO": {
        "base_color": [0.68, 0.14, 0.26, 1.0],
        "specular_roughness": 0.32,
        "specular_anisotropy": 0.45,
        "fuzz_weight": 0.65,
        "fuzz_color": [0.96, 0.58, 0.66, 1.0],
        "fuzz_roughness": 0.38,
    },
    "ANODIZED_METAL": {
        "base_color": [0.22, 0.44, 0.78, 1.0],
        "base_metalness": 0.94,
        "specular_roughness": 0.24,
        "specular_anisotropy": 0.35,
        "coat_weight": 0.25,
        "coat_roughness": 0.10,
    },
    "GLAZED_PORCELAIN": {
        "base_color": [0.94, 0.94, 0.96, 1.0],
        "specular_roughness": 0.20,
        "specular_ior": 1.52,
        "coat_weight": 1.0,
        "coat_roughness": 0.02,
        "coat_ior": 1.54,
        "subsurface_weight": 0.08,
    },
    "SOAP_FILM_IRIDESCENT": {
        "base_color": [0.92, 0.96, 1.0, 1.0],
        "specular_roughness": 0.04,
        "specular_ior": 1.34,
        "transmission_weight": 0.92,
        "thin_film_thickness": 420.0,
        "thin_film_ior": 1.38,
        "geometry_thin_walled": True,
    },
    "FROSTED_QUARTZ": {
        "base_color": [0.88, 0.95, 0.99, 1.0],
        "specular_roughness": 0.28,
        "specular_ior": 1.544,
        "transmission_weight": 0.85,
        "coat_weight": 0.20,
        "coat_roughness": 0.12,
    },
    "GOLD_18K_YELLOW": {
        "base_color": [0.98, 0.78, 0.34, 1.0],
        "base_metalness": 1.0,
        "specular_roughness": 0.06,
        "specular_anisotropy": 0.08,
    },
    "GOLD_18K_ROSE": {
        "base_color": [0.95, 0.65, 0.56, 1.0],
        "base_metalness": 1.0,
        "specular_roughness": 0.06,
        "specular_anisotropy": 0.08,
    },
    "GOLD_18K_WHITE": {
        "base_color": [0.86, 0.85, 0.82, 1.0],
        "base_metalness": 1.0,
        "specular_roughness": 0.05,
        "specular_anisotropy": 0.05,
    },
    "PLATINUM_950": {
        "base_color": [0.67, 0.64, 0.59, 1.0],
        "base_metalness": 1.0,
        "specular_roughness": 0.05,
        "specular_anisotropy": 0.05,
    },
    "STERLING_SILVER_925": {
        "base_color": [0.94, 0.94, 0.93, 1.0],
        "base_metalness": 1.0,
        "specular_roughness": 0.07,
    },
    "DIAMOND": {
        "base_color": [0.99, 0.99, 1.0, 1.0],
        "specular_roughness": 0.005,
        "specular_ior": 2.417,
        "transmission_weight": 1.0,
        "transmission_dispersion_scale": 1.0,
        "transmission_dispersion_abbe_number": 55.3,
    },
    "MOISSANITE": {
        "base_color": [0.98, 0.99, 1.0, 1.0],
        "specular_roughness": 0.005,
        "specular_ior": 2.65,
        "transmission_weight": 1.0,
        "transmission_dispersion_scale": 1.0,
        "transmission_dispersion_abbe_number": 24.0,
    },
    "RUBY": {
        "base_color": [0.82, 0.04, 0.12, 1.0],
        "specular_roughness": 0.015,
        "specular_ior": 1.77,
        "transmission_weight": 1.0,
        "transmission_dispersion_scale": 1.0,
        "transmission_dispersion_abbe_number": 72.2,
    },
    "SAPPHIRE": {
        "base_color": [0.06, 0.18, 0.78, 1.0],
        "specular_roughness": 0.015,
        "specular_ior": 1.77,
        "transmission_weight": 1.0,
        "transmission_dispersion_scale": 1.0,
        "transmission_dispersion_abbe_number": 72.2,
    },
    "EMERALD": {
        "base_color": [0.05, 0.56, 0.26, 1.0],
        "specular_roughness": 0.025,
        "specular_ior": 1.58,
        "transmission_weight": 1.0,
        "transmission_dispersion_scale": 1.0,
        "transmission_dispersion_abbe_number": 56.0,
    },
    "PEARL": {
        "base_color": [0.96, 0.94, 0.91, 1.0],
        "specular_roughness": 0.16,
        "specular_ior": 1.53,
        "subsurface_weight": 0.35,
        "subsurface_radius": 0.004,
        "coat_weight": 0.85,
        "coat_roughness": 0.04,
        "thin_film_thickness": 380.0,
        "thin_film_ior": 1.53,
    },
}

OPENPBR_OPS = ("CREATE_OR_UPDATE", "APPLY_PRESET", "GENERATE_SWATCH", "INSPECT", "TOGGLE_NODE_PREVIEWS")
MATERIALX_OPS = ("EXPORT_MTLX", "IMPORT_MTLX", "VALIDATE_MTLX")
POM_OPS = ("INSTALL_POM", "CONFIGURE_POM", "REMOVE_POM")

OPENPBR_MATERIAL_SCHEMA = obj({
    "operation": enum(OPENPBR_OPS, "CREATE_OR_UPDATE"),
    "material_name": nullable(text(64)),
    "preset": enum(tuple(OPENPBR_PRESETS.keys()), "CUSTOM"),
    "base_weight": nullable(number(0.0, 1.0)),
    "base_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "base_diffuse_roughness": nullable(number(0.0, 1.0)),
    "base_metalness": nullable(number(0.0, 1.0)),
    "specular_weight": nullable(number(0.0, 2.0)),
    "specular_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "specular_roughness": nullable(number(0.0, 1.0)),
    "specular_ior": nullable(number(1.0, 3.0)),
    "specular_anisotropy": nullable(number(0.0, 1.0)),
    "transmission_weight": nullable(number(0.0, 1.0)),
    "transmission_dispersion_scale": nullable(number(0.0, 1.0)),
    "transmission_dispersion_abbe_number": nullable(number(9.0, 91.0)),
    "subsurface_weight": nullable(number(0.0, 1.0)),
    "subsurface_radius": nullable(number(0.001, 1.0)),
    "coat_weight": nullable(number(0.0, 1.0)),
    "coat_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "coat_roughness": nullable(number(0.0, 1.0)),
    "coat_ior": nullable(number(1.0, 3.0)),
    "fuzz_weight": nullable(number(0.0, 1.0)),
    "fuzz_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "fuzz_roughness": nullable(number(0.0, 1.0)),
    "thin_film_thickness": nullable(number(0.0, 2000.0)),
    "thin_film_ior": nullable(number(1.0, 3.0)),
    "emission_luminance": nullable(number(0.0, 100.0)),
    "emission_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "geometry_opacity": nullable(number(0.0, 1.0)),
    "geometry_thin_walled": nullable(boolean(False)),
    "assign_to_target": boolean(True),
    "render_swatch": boolean(False),
    "swatch_path": nullable(text(512)),
    "swatch_size": integer(64, 512, 128),
    "enable_node_previews": boolean(True),
}, required=("operation",))

MATERIALX_IO_SCHEMA = obj({
    "operation": enum(MATERIALX_OPS, "EXPORT_MTLX"),
    "filepath": nullable(text(512)),
    "material_name": nullable(text(64)),
    "mtlx_xml": nullable(text(32000)),
    "target_object": NULLABLE_POINTER,
    "assign_to_target": boolean(True),
}, required=("operation",))

POM_SCHEMA = obj({
    "operation": enum(POM_OPS, "INSTALL_POM"),
    "material_name": nullable(text(64)),
    "height_image": nullable(text(128)),
    "depth_scale": number(0.001, 0.25, 0.04),
    "steps": integer(4, 24, 12),
    "self_shadow": boolean(True),
    "shadow_softness": number(0.05, 1.0, 0.35),
    "uv_map": nullable(text(64)),
}, required=("operation",))

OPENPBR_SCHEMAS = {
    "openpbr_material": OPENPBR_MATERIAL_SCHEMA,
    "materialx_io": MATERIALX_IO_SCHEMA,
    "parallax_occlusion_map": POM_SCHEMA,
}
OPENPBR_SCENE_KINDS = frozenset({"materialx_io"})
OPENPBR_MUTATIONS = {
    "openpbr_material": ("object", "materials", "images"),
    "materialx_io": ("materials", "object"),
    "parallax_occlusion_map": ("object", "materials", "images"),
}
OPENPBR_GEOMETRY_KEEPS = frozenset({"openpbr_material", "materialx_io", "parallax_occlusion_map"})
OPENPBR_NOTES = {
    "openpbr_material": (
        "openpbr_material: creates or updates OpenPBR Surface physically-based shaders (Base/Specular/"
        "Transmission/Subsurface/Coat/Fuzz/Thin Film/Emission) and renders studio preview swatches."
    ),
    "materialx_io": (
        "materialx_io: validates, exports, and imports standards-compliant MaterialX v1.39 OpenPBR Surface "
        ".mtlx XML documents cleanly without external library runtime dependencies."
    ),
    "parallax_occlusion_map": (
        "parallax_occlusion_map: installs a native tangent-space multi-step ray-marched Parallax Occlusion "
        "Mapping (POM) shader node group with self-shadowing and bump displacement on EEVEE and Cycles."
    ),
}


def openpbr_spec_rules():
    def _canon_mtlx(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"IMPORT_MTLX", "VALIDATE_MTLX"} and not p.get("mtlx_xml") and not p.get("filepath"):
            raise ValueError(f"materialx_io {p['operation']} requires filepath or mtlx_xml")
    return {"materialx_io": _canon_mtlx}


def openpbr_references(operation):
    if operation.get("kind") == "materialx_io":
        tgt = operation.get("parameters", {}).get("target_object")
        if isinstance(tgt, str) and tgt.strip():
            return [tgt]
    return []
