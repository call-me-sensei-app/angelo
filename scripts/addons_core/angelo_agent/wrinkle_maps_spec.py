# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed pure-Python specs, typed schema, and engine export manifest for Dynamic Wrinkle & Tension Maps.

Imports NO ``bpy`` and NO ``numpy`` so bare system ``python3`` release gates, UI cards, and schema
registries stay dependency-free.
"""

from types import MappingProxyType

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
from .cloth_fabric_library import FABRIC_PRESETS

WRINKLE_MAP_OPERATIONS = ("INSTALL_TENSION", "BAKE_PHYSICS_WRINKLES", "WIRE_SHADER", "FULL_PIPELINE")
WRINKLE_TARGET_MODES = ("CLOTHING", "FACE", "GENERIC")

WRINKLE_MOD_NAME = "Angelo_Wrinkle_Tension"
WRINKLE_NODE_GROUP_NAME = "Angelo_Wrinkle_Tension_GN"
WRINKLE_SHADER_FRAME_NAME = "Angelo_Wrinkle_Normal_Mix"

ATTR_REST_EDGE_LEN = "angelo_rest_edge_len"
ATTR_TENSION_COMPRESS = "angelo_tension_compress"
ATTR_TENSION_STRETCH = "angelo_tension_stretch"
ATTR_WRINKLE_REGIONS = "angelo_wrinkle_regions"
WRINKLE_PACK_PROP = "angelo_wrinkle_pack_manifest"

WRINKLE_REGION_CHANNELS = MappingProxyType({
    "CLOTHING": MappingProxyType({"R": "shoulder_upper_arm", "G": "elbow_mid_sleeve", "B": "torso_waist", "A": "hip_lower_leg"}),
    "FACE": MappingProxyType({"R": "forehead_brow", "G": "eye_temple", "B": "cheek_nasolabial", "A": "mouth_jaw"}),
    "GENERIC": MappingProxyType({"R": "upper_band", "G": "upper_mid_band", "B": "lower_mid_band", "A": "lower_band"}),
})

WRINKLE_TENSION_MAPS_SCHEMA = obj({
    "operation": enum(WRINKLE_MAP_OPERATIONS, "FULL_PIPELINE"),
    "target_mode": enum(WRINKLE_TARGET_MODES, "CLOTHING"),
    "body_object": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    "resolution": integer(128, 2048, 512),
    "tension_sensitivity": number(0.25, 10.0, 3.0),
    "compress_normal_strength": number(0.0, 2.0, 1.0),
    "stretch_normal_strength": number(0.0, 2.0, 0.7),
    "wrinkle_ao_strength": number(0.0, 1.0, 0.45),
    "sim_steps": integer(0, 40, 14),
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
    "compress_shape_key": nullable(text(64)),
    "stretch_shape_key": nullable(text(64)),
    "compress_frame": nullable(integer(-10000, 100000)),
    "stretch_frame": nullable(integer(-10000, 100000)),
    "region_gains": array(number(0.0, 2.0), 4, 4, [1.0, 1.0, 1.0, 1.0]),
    "pack_images": boolean(True),
})

WRINKLE_MAPS_SCHEMAS = {
    "wrinkle_tension_maps": WRINKLE_TENSION_MAPS_SCHEMA,
}

WRINKLE_MAPS_KINDS = frozenset(WRINKLE_MAPS_SCHEMAS)

WRINKLE_MAPS_MUTATIONS = {
    "wrinkle_tension_maps": ("object", "mesh", "modifiers", "materials"),
}

WRINKLE_MAPS_NOTES = {
    "wrinkle_tension_maps": (
        "wrinkle_tension_maps: builds real-time animation- and tension-driven dynamic wrinkle normal maps "
        "for clothing or facial rigs — installs a zero-Python Geometry Nodes edge-strain modifier "
        "(angelo_tension_compress / angelo_tension_stretch), bakes physics-simulated or shape-key tangent-space "
        "Normal_Rest / Normal_Compress / Normal_Stretch + Wrinkle_AO + RGBA region masks onto packed images, "
        "and wires a live wrinkle-blending shader ready for EEVEE Next, Cycles, and real-time game export."
    ),
}


def canonical_wrinkle_tension_maps(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] is not None and params["body_object"] == target:
        raise ValueError("wrinkle_tension_maps body_object must differ from target")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("wrinkle_tension_maps armature must differ from target")
    if (
        params["compress_shape_key"] is not None
        and params["stretch_shape_key"] is not None
        and params["compress_shape_key"] == params["stretch_shape_key"]
    ):
        raise ValueError("wrinkle_tension_maps compress_shape_key and stretch_shape_key must differ")


def wrinkle_maps_spec_rules():
    return {"wrinkle_tension_maps": canonical_wrinkle_tension_maps}


def wrinkle_maps_references(operation):
    if operation["kind"] not in WRINKLE_MAPS_KINDS:
        return []
    params = operation["parameters"]
    refs = []
    if params.get("body_object") is not None:
        refs.append(params["body_object"])
    if params.get("armature") is not None:
        refs.append(params["armature"])
    return refs


def wrinkle_maps_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in WRINKLE_MAPS_KINDS:
        return v, e, f
    res = max(128, int(params.get("resolution", 512)))
    mult = 2 if res <= 512 else (4 if res <= 1024 else 8)
    return v * mult, e * mult, f * mult


def build_wrinkle_pack_manifest(
    mesh_name,
    *,
    target_mode="CLOTHING",
    uv_map="UVMap_Packed",
    resolution=512,
    tension_sensitivity=3.0,
    compress_strength=1.0,
    stretch_strength=0.7,
    wrinkle_ao_strength=0.45,
    region_gains=(1.0, 1.0, 1.0, 1.0),
    image_names=None,
    normal_convention="OPENGL_TANGENT_Y_UP",
):
    """Build a clean, engine-agnostic JSON manifest for Unity / Unreal / Godot / glTF wrinkle shaders."""
    mode_u = str(target_mode or "CLOTHING").upper()
    if mode_u not in WRINKLE_TARGET_MODES:
        mode_u = "GENERIC"
    imgs = dict(image_names or {})
    rg = [round(float(x), 4) for x in (region_gains or (1.0, 1.0, 1.0, 1.0))][:4]
    return {
        "schema_version": 1,
        "mesh_name": str(mesh_name),
        "target_mode": mode_u,
        "uv_map": str(uv_map),
        "resolution": int(resolution),
        "normal_convention": str(normal_convention),
        "attributes": {
            "rest_edge_length": ATTR_REST_EDGE_LEN,
            "tension_compress": ATTR_TENSION_COMPRESS,
            "tension_stretch": ATTR_TENSION_STRETCH,
            "regional_mask": ATTR_WRINKLE_REGIONS,
        },
        "region_channels": dict(WRINKLE_REGION_CHANNELS[mode_u]),
        "parameters": {
            "tension_sensitivity": round(float(tension_sensitivity), 4),
            "compress_normal_strength": round(float(compress_strength), 4),
            "stretch_normal_strength": round(float(stretch_strength), 4),
            "wrinkle_ao_strength": round(float(wrinkle_ao_strength), 4),
            "region_gains_rgba": rg,
        },
        "textures": {
            "normal_rest": imgs.get("normal_rest", ""),
            "normal_compress": imgs.get("normal_compress", ""),
            "normal_stretch": imgs.get("normal_stretch", ""),
            "wrinkle_ao": imgs.get("wrinkle_ao", ""),
            "wrinkle_regions_rgba": imgs.get("wrinkle_regions_rgba", ""),
        },
    }
