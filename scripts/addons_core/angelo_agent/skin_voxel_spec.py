# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Geodesic Voxel Skin Binding, Non-Destructive Skin Weight Layers & Cached Playback (NO_NUMPY_OK)."""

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
from .weight_inpaint_spec import WEIGHT_TRANSFER_SCHEMA_PROPS

SKIN_LAYERS_PROP = "angelo_skin_layers_v1"
PLAYBACK_CACHE_PROP = "angelo_playback_cache_v1"

BIND_MODES = ("GEODESIC_VOXEL", "HYBRID_HEAT")
LAYER_OPS = ("INIT_BASE", "ADD_LAYER", "UPDATE_LAYER", "REMOVE_LAYER", "MIRROR_X", "BAKE_TO_MESH", "TRANSFER")
LAYER_MIX_MODES = ("ADD", "SUBTRACT", "OVERRIDE", "MULTIPLY")
CACHE_OPS = ("ENABLE_AND_WARM", "ENABLE_BACKGROUND", "STOP_BACKGROUND", "STATUS", "CLEAR_CACHE", "BENCHMARK_PLAYBACK")

SKIN_VOXEL_BIND_SCHEMA = obj({
    "armature": text(64),
    "voxel_resolution": integer(8, 64, 24),
    "falloff": number(0.5, 12.0, 4.0),
    "max_influences": integer(1, 8, 4),
    "bind_mode": enum(BIND_MODES, "GEODESIC_VOXEL"),
    "add_armature_modifier": boolean(True),
}, required=("armature",))

SKIN_WEIGHT_LAYER_SCHEMA = obj({
    "operation": enum(LAYER_OPS, "ADD_LAYER"),
    "layer_name": nullable(text(48)),
    "mix_mode": enum(LAYER_MIX_MODES, "ADD"),
    "influence": number(0.0, 2.0, 1.0),
    "muted": boolean(False),
    "solo": boolean(False),
    "bone_name": nullable(text(64)),
    "vertex_indices": nullable(array(integer(0, 1000000), 1, 100000)),
    "weight_value": number(0.0, 1.0, 0.5),
    "source_object": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    **WEIGHT_TRANSFER_SCHEMA_PROPS,
}, required=("operation",))

PLAYBACK_CACHE_SCHEMA = obj({
    "operation": enum(CACHE_OPS, "ENABLE_AND_WARM"),
    "frame_start": nullable(integer(-1000, 100000)),
    "frame_end": nullable(integer(-1000, 100000)),
    "step": integer(1, 16, 1),
    "cache_physics": boolean(True),
}, required=("operation",))

SKIN_VOXEL_SCHEMAS = {
    "skin_voxel_bind": SKIN_VOXEL_BIND_SCHEMA,
    "skin_weight_layer": SKIN_WEIGHT_LAYER_SCHEMA,
    "playback_cache_manage": PLAYBACK_CACHE_SCHEMA,
}
SKIN_VOXEL_SCENE_KINDS = frozenset({"playback_cache_manage"})
SKIN_VOXEL_MUTATIONS = {
    "skin_voxel_bind": ("object", "mesh", "modifiers", "vertex_groups"),
    "skin_weight_layer": ("object", "mesh", "modifiers", "vertex_groups"),
    "playback_cache_manage": ("object",),
}
SKIN_VOXEL_GEOMETRY_KEEPS = frozenset(SKIN_VOXEL_SCHEMAS.keys())
SKIN_VOXEL_NOTES = {
    "skin_voxel_bind": (
        "skin_voxel_bind: computes solid interior voxelization + BVH barrier-checked Multi-Source Dijkstra "
        "geodesic heat diffusion to bind weights with zero cross-gap bleed and max-influence normalization."
    ),
    "skin_weight_layer": (
        "skin_weight_layer: manages non-destructive skin weight layers (Init Base, Add/Update/Remove Layer, "
        "L/R X-Mirror, Bake) and Robust Weight Transfer via harmonic inpainting (operation='TRANSFER' from "
        "source_object with Point/Cross-Shell double-wall coupling, Transfer/Inpaint masks, Anatomy Guard & 4-bone cap)."
    ),
    "playback_cache_manage": (
        "playback_cache_manage: pre-warms and caches animated scene/cloth playback frames across timeline "
        "ranges with cold vs warm evaluation telemetry."
    ),
}


def skin_voxel_spec_rules():
    def _canon_layer(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"UPDATE_LAYER", "REMOVE_LAYER"} and not p.get("layer_name"):
            raise ValueError(f"skin_weight_layer {p['operation']} requires layer_name")
        if p["operation"] in {"ADD_LAYER", "UPDATE_LAYER"} and not p.get("bone_name"):
            raise ValueError(f"skin_weight_layer {p['operation']} requires bone_name")
        if p["operation"] == "TRANSFER" and not p.get("source_object"):
            raise ValueError("skin_weight_layer TRANSFER requires source_object")
        if p["operation"] == "TRANSFER" and p.get("source_object") == result.get("target"):
            raise ValueError("skin_weight_layer TRANSFER source_object must differ from target")
    def _canon_cache(result, _raw):
        p = result["parameters"]
        if p.get("frame_start") is not None and p.get("frame_end") is not None and int(p["frame_end"]) < int(p["frame_start"]):
            raise ValueError("playback_cache_manage frame_end must be >= frame_start")
    return {"skin_weight_layer": _canon_layer, "playback_cache_manage": _canon_cache}


def skin_voxel_references(operation):
    kind = operation.get("kind")
    params = operation.get("parameters", {})
    if kind == "skin_voxel_bind":
        arm = params.get("armature")
        if isinstance(arm, str) and arm.strip():
            return [arm]
    if kind == "skin_weight_layer" and params.get("operation") == "TRANSFER":
        refs = []
        for k in ("source_object", "armature"):
            val = params.get(k)
            if isinstance(val, str) and val.strip():
                refs.append(val)
        return refs
    return []
