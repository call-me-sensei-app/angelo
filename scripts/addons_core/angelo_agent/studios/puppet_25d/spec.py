# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema & constants for Angelo v4.0.0 2.5D Layered Puppet & 2D-Look 3D Camera Cheats (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

PUPPET_25D_OPS = (
    "INSPECT",
    "DECOMPOSE_IMAGE",
    "BUILD_PUPPET",
    "ATTACH_TO_BODY",
    "SETUP_3D_VIEW_CHEAT",
    "SET_PARAMS",
    "BAKE_TURN_PREVIEW",
    "EXPORT_PSD",
    "EXPORT_ENGINE_SCRIPTS",
    "REMOVE",
)

PUPPET_PRESETS = ("ANIME_PORTRAIT", "CHIBI_PUPPET", "HYBRID_HEAD_ONLY")
PUPPET_SHADING_MODES = ("CEL_LIT", "UNLIT_2D", "PRINCIPLED_3D")
ALPHA_MODES = ("DITHERED", "CUTOUT", "BLENDED")
CAMERA_COUPLING_MODES = ("HEAD_TURN_DRIVER", "YAW_BILLBOARD_FFD", "NONE")
VIEW_CHEAT_STYLES = ("ANIME_2D", "SUBTLE_3Q", "EXPRESSIVE_CEL")
TURN_PREVIEW_MODES = ("YAW_PITCH_SWEEP", "ORBIT_360", "IDLE_SWAY")

LAYER_ITEM_SCHEMA = obj({
    "name": text(64),
    "image_path": text(512),
    "role": nullable(enum((
        "back_hair", "body", "neck", "ears", "head_base",
        "eye_sclera_L", "eye_sclera_R", "eye_iris_L", "eye_iris_R",
        "eye_lid_L", "eye_lid_R", "brow_L", "brow_R",
        "nose", "mouth", "side_hair_L", "side_hair_R", "bangs", "accessory",
    ))),
    "z_index": nullable(integer(-32, 32)),
    "parallax": nullable(number(-1.5, 1.5)),
    "curvature": nullable(number(0.0, 1.0)),
    "clip_to": nullable(text(64)),
    "opacity": number(0.0, 1.0, 1.0),
}, required=("name", "image_path"))

PUPPET_25D_SCHEMA = obj({
    "operation": enum(PUPPET_25D_OPS, "INSPECT"),
    "target_object": nullable(text(128)),
    "puppet_name": nullable(text(64)),
    "alias": nullable(text(64)),
    "body_object": nullable(text(128)),
    "body_armature": nullable(text(128)),
    "head_bone": nullable(text(64)),
    "camera_object": nullable(text(128)),
    "image_path": nullable(text(512)),
    "psd_path": nullable(text(512)),
    "layers_dir": nullable(text(512)),
    "layers": array(LAYER_ITEM_SCHEMA, 0, 64, []),
    "output_dir": nullable(text(512)),
    "output_path": nullable(text(512)),
    "preset": enum(PUPPET_PRESETS, "ANIME_PORTRAIT"),
    "resolution": integer(128, 2048, 512),
    "height_m": nullable(number(0.15, 4.0)),
    "z_spacing_mm": nullable(number(0.5, 25.0)),
    "grid_subdiv": integer(4, 32, 12),
    "curvature": nullable(number(0.0, 1.0)),
    "shading_mode": enum(PUPPET_SHADING_MODES, "CEL_LIT"),
    "alpha_mode": enum(ALPHA_MODES, "DITHERED"),
    "camera_coupling": enum(CAMERA_COUPLING_MODES, "HEAD_TURN_DRIVER"),
    "max_turn_deg": nullable(number(10.0, 65.0)),
    "shadow_proxy": boolean(True),
    "neck_collar": boolean(True),
    "style": nullable(enum(VIEW_CHEAT_STYLES)),
    "strength": nullable(number(0.0, 2.0)),
    "depth_flatten": nullable(number(0.0, 0.6)),
    "frame_start": integer(1, 10000, 1),
    "frame_end": integer(2, 10000, 96),
    "preview_mode": enum(TURN_PREVIEW_MODES, "YAW_PITCH_SWEEP"),
    "spring_stiffness": number(1.0, 60.0, 14.0),
    "spring_damping": number(0.05, 2.0, 0.32),
    "also_export_psd": boolean(False),
    "overwrite": boolean(False),
}, required=("operation",))

PUPPET_25D_SCHEMAS = {"puppet_25d_ops": PUPPET_25D_SCHEMA}
PUPPET_25D_SCENE_KINDS = frozenset({"puppet_25d_ops"})
PUPPET_25D_GEOMETRY_KEEPS = ("puppet_25d_ops",)
PUPPET_25D_MUTATIONS = {"puppet_25d_ops": ("creates", "object", "mesh", "armature", "material", "shape_key")}

PUPPET_25D_NOTES = {
    "puppet_25d_ops": (
        "3D-native 2.5D Layered Puppet, Hybrid 2.5D-Head-on-3D-Body & Full-360° 2D-Look 3D Camera Cheat Studio "
        "(zero proprietary Live2D SDK). BUILD_PUPPET creates concentric curved Z-stratified cutout cards from a "
        "layered .psd (full Unicode lumi names), single portrait, layers_dir, or starter preset with dynamic "
        "sclera-anchored eye-iris clipping, Armature + spring hair bones, spherical-shell Head-Turn FFD + core "
        "ARKit-named facial expression keys (blink/gaze/brow/jaw/smile/cheek), rear 3D shadow proxy, and "
        "Python-free C Simple Expression drivers. ATTACH_TO_BODY mounts an upright 2.5D head onto any 3D body or "
        "armature with a 3D neck collar bridge. SETUP_3D_VIEW_CHEAT adds 6 neck-seam-safe symmetric corrective "
        "shape keys driven in C (pose-aware HeadPivot + XYZ CamRef tracking the scene camera) onto any 3D anime "
        "head or full-body character. EXPORT_PSD writes layered Adobe PSD v1 files; EXPORT_ENGINE_SCRIPTS writes "
        "Unity C#, Godot 4 GDScript, Three.js JS & Unreal spec JSON."
    ),
}
