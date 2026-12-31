# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Google GNM Parametric Human Head & Body Studio + OpenXR 68 (NO_NUMPY_OK)."""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)
from .facial_hair_spec import (
    FACIAL_HAIR_OUTPUT_MODES,
    FACIAL_HAIR_PRESETS,
    FACIAL_HAIR_REGIONS,
)

GNM_OPERATIONS = (
    "GENERATE_HEAD",
    "UPDATE_IDENTITY",
    "GENERATE_BODY",
    "UPDATE_BODY",
    "SET_EXPRESSION",
    "BRIDGE_OPENXR_ARKIT",
    "STITCH_NECK_SEAM",
    "PHOTO_TO_HEAD",
    "BAKE_SKIN_PBR",
    "EDIT_SLIDERS_MM",
    "LIST_SLIDERS",
    "HISTORY_REVERT",
    "INSPECT_HEAD",
    "GROOM_FACIAL_HAIR",
    "VIDEO_FACE_CAPTURE",
    "STABILIZE_FACE",
    "PACK_STATUS",
    "DOWNLOAD_PACK",
)

GNM_PACKS = ("HEAD", "BODY", "CAPTURE", "BOTH")
GNM_SMOOTHING_MODES = ("ADAPTIVE", "LIGHT", "STRONG", "NONE")

GNM_PRESETS = (
    "NEUTRAL_ADULT",
    "YOUNG_FEMININE",
    "MATURE_MASCULINE",
    "STYLIZED_REALISTIC",
    "ELDER_CHARACTER",
)

GNM_SHAPE_STANDARDS = ("OPENXR_68", "ARKIT_52", "BOTH")

_FRAME_WEIGHTS_MAP = {
    "type": "object",
    "properties": {},
    "required": [],
    "propertyNames": {"pattern": r"^[A-Za-z][A-Za-z0-9_]{0,63}$"},
    "additionalProperties": number(0.0, 1.0),
    "maxProperties": 128,
}

_SLIDERS_MM_MAP = {
    "type": "object",
    "properties": {},
    "required": [],
    "propertyNames": {"pattern": r"^[A-Za-z][A-Za-z0-9_-]{0,47}$"},
    "additionalProperties": number(-25.0, 25.0),
    "maxProperties": 64,
}

_FACIAL_HAIR_REGION_CFG = obj({
    "enabled": nullable({"type": "boolean"}),
    "density": nullable(number(0.0, 3.0)),
    "length_mm": nullable(number(1.0, 120.0)),
    "thickness_mm": nullable(number(0.15, 3.0)),
    "sweep_deg": nullable(number(-60.0, 60.0)),
    "lift_deg": nullable(number(-45.0, 60.0)),
    "goatee_only": nullable({"type": "boolean"}),
    "color": nullable(array(number(0.0, 1.0), 3, 3)),
})

_FACIAL_HAIR_REGIONS_MAP = nullable(obj({
    r: nullable(_FACIAL_HAIR_REGION_CFG) for r in FACIAL_HAIR_REGIONS
}))

_BODY_PARAMS_SCHEMA = nullable(obj({
    "height_m": nullable(number(1.2, 2.2)),
    "build": nullable(number(-1.0, 1.0)),
    "legs": nullable(number(-1.0, 1.0)),
    "arms": nullable(number(-1.0, 1.0)),
    "shoulders": nullable(number(-1.0, 1.0)),
    "twist_rig": nullable({"type": "boolean"}),
    "preview_green": nullable({"type": "boolean"}),
}))

GNM_HEAD_SCHEMA = obj({
    "operation": enum(GNM_OPERATIONS, "GENERATE_HEAD"),
    "pack": enum(GNM_PACKS, "HEAD"),
    "head_name": text(64, "Angelo_GNM_Head"),
    "preset": enum(GNM_PRESETS, "NEUTRAL_ADULT"),
    "shape_standard": nullable(enum(GNM_SHAPE_STANDARDS)),
    "include_submeshes": boolean(True),
    "include_armature": boolean(True),
    "body": _BODY_PARAMS_SCHEMA,
    "age": number(-1.0, 1.0, 0.0),
    "gender_spectrum": number(-1.0, 1.0, 0.0),
    "jaw_width": number(-1.0, 1.0, 0.0),
    "cheekbone_height": number(-1.0, 1.0, 0.0),
    "nose_bridge": number(-1.0, 1.0, 0.0),
    "brow_ridge": number(-1.0, 1.0, 0.0),
    "lip_fullness": number(-1.0, 1.0, 0.0),
    "head_width": number(-1.0, 1.0, 0.0),
    "eye_yaw_deg": number(-35.0, 35.0, 0.0),
    "eye_pitch_deg": number(-25.0, 25.0, 0.0),
    "head_yaw_deg": number(-45.0, 45.0, 0.0),
    "head_pitch_deg": number(-35.0, 35.0, 0.0),
    "expression_name": nullable(text(64)),
    "expression_weight": number(0.0, 1.0, 0.8),
    "body_object": nullable(text(64)),
    "photo_path": nullable(text(512)),
    "photo_paths": array(text(512), 0, 5, []),
    "view_yaws_deg": array(number(-120.0, 120.0), 0, 5, []),
    "neutralize_expression": boolean(True),
    "bake_pbr": boolean(True),
    "pbr_resolution": integer(128, 2048, 1024),
    "delight_strength": number(0.0, 1.0, 0.78),
    "specular_removal": number(0.0, 1.0, 0.85),
    "pore_strength": number(0.0, 2.0, 0.65),
    "ao_strength": number(0.0, 1.0, 0.45),
    "skin_roughness": number(0.25, 0.85, 0.50),
    "lip_roughness": number(0.15, 0.70, 0.33),
    "sliders_mm": nullable(_SLIDERS_MM_MAP),
    "keep_sliders": array(text(48), 0, 16, []),
    "relative": boolean(False),
    "version_id": nullable(text(32)),
    "snapshot_label": nullable(text(64)),
    "facial_hair_preset": enum(FACIAL_HAIR_PRESETS, "BROWS_LASHES"),
    "facial_hair_regions": _FACIAL_HAIR_REGIONS_MAP,
    "facial_hair_color": nullable(array(number(0.0, 1.0), 3, 3)),
    "facial_hair_output": enum(FACIAL_HAIR_OUTPUT_MODES, "CURVES"),
    "facial_hair_seed": integer(0, 100000, 23),
    "remove_facial_hair": boolean(False),
    "video_path": nullable(text(512)),
    "params_npz_path": nullable(text(512)),
    "landmarks_2d": array(array(number(-2.0, 2.0), 2, 2), 0, 512, []),
    "frame_start": nullable(integer(-100000, 100000)),
    "frame_end": nullable(integer(-100000, 100000)),
    "frame_count": nullable(integer(2, 2400)),
    "frames_weights": array(_FRAME_WEIGHTS_MAP, 0, 2400, []),
    "smoothing": enum(GNM_SMOOTHING_MODES, "ADAPTIVE"),
    "smoothing_strength": number(0.0, 1.0, 1.0),
    "source": enum(("AUTO", "RAW", "ACTIVE"), "AUTO"),
    "revert_raw": boolean(False),
    "preserve_raw_action": boolean(True),
    "demo_preview": boolean(False),
    "pack_path": nullable(text(512)),
    "offload_server": boolean(False),
}, required=("operation",))

GNM_HEAD_SCHEMAS = {"gnm_head_studio": GNM_HEAD_SCHEMA}
GNM_HEAD_SCENE_KINDS = {"gnm_head_studio"}
GNM_HEAD_MUTATIONS = {"gnm_head_studio": ("scene", "object", "mesh", "armature", "materials", "images")}
GNM_HEAD_NOTES = {
    "gnm_head_studio": (
        "gnm_head_studio: parametric human heads & full GNM Bodies (UDIM 1001-1007 quad topology, 64-joint rig, "
        "OpenXR 68 <-> ARKit 52, PHOTO_TO_HEAD, BAKE_SKIN_PBR, 31mm EDIT_SLIDERS_MM + HISTORY_REVERT, "
        "GROOM_FACIAL_HAIR, smoothed VIDEO_FACE_CAPTURE [video/NPZ], and STABILIZE_FACE [revert_raw/source])."
    ),
}
GNM_HEAD_GEOMETRY_KEEPS = set()
