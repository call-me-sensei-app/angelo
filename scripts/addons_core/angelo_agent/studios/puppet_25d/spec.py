# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema & constants for Angelo 2.5D Puppet, 2D-Look Cheats & Camera-Axis Flattening (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

PUPPET_25D_OPS = (
    "INSPECT",
    "DECOMPOSE_IMAGE",
    "BUILD_PUPPET",
    "ATTACH_TO_BODY",
    "SETUP_3D_VIEW_CHEAT",
    "SETUP_CAMERA_FLATTEN",
    "TOGGLE_CAMERA_FLATTEN",
    "SETUP_THROUGH_BANGS",
    "TOGGLE_THROUGH_BANGS",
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
FLATTEN_MODES = ("AUTO_FOV", "MANUAL")
FLATTEN_AXIS_MODES = ("CAMERA_Z", "TO_CAMERA")
FLATTEN_REGION_MODES = ("HEAD", "WHOLE", "CUSTOM_VGROUP")
THROUGH_BANGS_PARTS = ("LASHES_BROWS", "LASHES_ONLY", "EYES_AND_BROWS")
PARAM_SCOPES = ("AUTO", "CAMERA_FLATTEN", "THROUGH_BANGS", "VIEW_CHEAT", "PUPPET_25D")
REMOVE_SCOPES = ("ALL", "VIEW_CHEAT", "CAMERA_FLATTEN", "THROUGH_BANGS")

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
    "linked_objects": array(text(128), 0, 128, []),
    "auto_link_parts": nullable(boolean(True)),
    "flatten_mode": nullable(enum(FLATTEN_MODES)),
    "flatten_amount": nullable(number(0.0, 0.95)),
    "target_focal_mm": nullable(number(35.0, 300.0)),
    "axis_mode": nullable(enum(FLATTEN_AXIS_MODES)),
    "region_mode": nullable(enum(FLATTEN_REGION_MODES)),
    "neck_feather": nullable(number(0.05, 1.5)),
    "distance_falloff_m": nullable(number(0.0, 50.0)),
    "mask_vertex_group": nullable(text(64)),
    "preserve_normals": nullable(boolean(True)),
    "enabled": nullable(boolean(True)),
    "param_scope": nullable(enum(PARAM_SCOPES)),
    "include_flatten_shaders": nullable(boolean(False)),
    "include_through_bangs_shaders": nullable(boolean(False)),
    "hair_object": nullable(text(128)),
    "eye_object": nullable(text(128)),
    "through_bangs_parts": nullable(enum(THROUGH_BANGS_PARTS)),
    "through_bangs_opacity": nullable(number(0.0, 1.0)),
    "through_bangs_offset_mm": nullable(number(0.0, 20.0)),
    "max_hair_depth_m": nullable(number(0.01, 0.50)),
    "profile_fade_start_deg": nullable(number(0.0, 89.0)),
    "profile_fade_end_deg": nullable(number(1.0, 90.0)),
    "tint_color": nullable(array(number(0.0, 1.0), 3, 4)),
    "remove_scope": nullable(enum(REMOVE_SCOPES)),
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
PUPPET_25D_MUTATIONS = {"puppet_25d_ops": ("creates", "object", "mesh", "armature", "material", "shape_key", "modifier")}

PUPPET_25D_NOTES = {
    "puppet_25d_ops": (
        "3D-native 2.5D Layered Puppet, Hybrid 2.5D-Head-on-3D-Body, Full-360° 2D-Look 3D Camera Cheats & "
        "Dynamic Camera-Axis Perspective Flattening (Guilty Gear wide-angle distortion correction; zero Live2D SDK). "
        "BUILD_PUPPET creates concentric curved Z-stratified cutout cards from a layered .psd, portrait, or preset "
        "with sclera-anchored eye-iris clipping, Armature + spring hair bones, Head-Turn FFD + ARKit-named keys, "
        "shadow proxy, and C Simple Expression drivers. ATTACH_TO_BODY mounts an upright 2.5D head onto a 3D body. "
        "SETUP_3D_VIEW_CHEAT adds 6 camera-angle corrective shape keys driven in C. SETUP_CAMERA_FLATTEN installs a "
        "compiled Blender 5.3 Geometry Nodes modifier (Angelo_CameraFlatten_GN, zero Python handlers) compressing "
        "head+hair (with smooth neck/collar masking) or whole-body depth along the live active camera's viewing axis "
        "(AUTO_FOV telephoto equivalence or MANUAL 0..0.95) across linked hair/eyes while preserving pre-flatten "
        "CORNER shading normals bit-for-bit; TOGGLE_CAMERA_FLATTEN toggles instant Before/After comparison. "
        "SETUP_THROUGH_BANGS installs native EEVEE+Cycles Through-Bangs (透過前髪) eye/lash/brow visibility via "
        "Angelo_ThroughBangs_GN camera-ray pullback (0 px shift, automatic profile fade, zero double-draw, zero Goo Engine); "
        "TOGGLE_THROUGH_BANGS toggles instant Before/After. "
        "EXPORT_PSD writes layered PSD v1; EXPORT_ENGINE_SCRIPTS writes Unity, Godot, Three.js & Unreal scripts/shaders."
    ),
}
