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

GNM_OPERATIONS = (
    "GENERATE_HEAD",
    "UPDATE_IDENTITY",
    "GENERATE_BODY",
    "UPDATE_BODY",
    "SET_EXPRESSION",
    "BRIDGE_OPENXR_ARKIT",
    "STITCH_NECK_SEAM",
    "PHOTO_TO_HEAD",
    "VIDEO_FACE_CAPTURE",
    "PACK_STATUS",
    "DOWNLOAD_PACK",
)

GNM_PACKS = ("HEAD", "BODY", "CAPTURE", "BOTH")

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
    "video_path": nullable(text(512)),
    "landmarks_2d": array(array(number(-2.0, 2.0), 2, 2), 0, 128, []),
    "frame_start": integer(1, 100000, 1),
    "frame_count": nullable(integer(2, 2400)),
    "frames_weights": array(_FRAME_WEIGHTS_MAP, 0, 2400, []),
    "demo_preview": boolean(False),
    "pack_path": nullable(text(512)),
    "offload_server": boolean(False),
}, required=("operation",))

GNM_HEAD_SCHEMAS = {"gnm_head_studio": GNM_HEAD_SCHEMA}
GNM_HEAD_SCENE_KINDS = {"gnm_head_studio"}
GNM_HEAD_MUTATIONS = {"gnm_head_studio": ("scene", "object", "mesh", "armature", "materials", "images")}
GNM_HEAD_NOTES = {
    "gnm_head_studio": (
        "gnm_head_studio: generates and edits parametric realistic human heads and full GNM Bodies (Apache-2.0 GNM "
        "v4.0 UDIM 1001-1007 quad topology, 64-joint + 28-twist-driver body rig, eyes/teeth/gums/tongue, "
        "XR_ANDROID_face_tracking OpenXR 68 <-> ARKit 52 bridge, photo-to-head fit, and video face capture)."
    ),
}
GNM_HEAD_GEOMETRY_KEEPS = set()
