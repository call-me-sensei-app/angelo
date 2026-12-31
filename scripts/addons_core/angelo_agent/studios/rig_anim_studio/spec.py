# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema & constants for Angelo v4.0.0 Procedural Rigging, Shot Sculpt & Live Cage Studio (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, stated, text, vector
from ..parametric_character.spec import SECONDARY_CHAIN_LAYOUTS, SECONDARY_SPRING_PRESET_NAMES

RIG_ANIM_STUDIO_OPS = (
    "INSPECT",
    "DIRECT_MESH_POSE",
    "SHOT_SCULPT_CAPTURE",
    "SHOT_SCULPT_RETIME",
    "SHOT_SCULPT_REMOVE",
    "STICKY_PIN_APPLY",
    "RIG_BLUEPRINT_BUILD",
    "RIG_BLUEPRINT_REBUILD",
    "RIG_REF_LAYER_ADD",
    "RIG_REF_LAYER_REMOVE",
    "SKIN_LAYER_SET",
    "SKIN_LAYER_COMPILE",
    "DEFORMER_APPLY",
    "CAGE_STREAM_CONFIG",
    "CAGE_CACHE_EXPORT",
    "PLAYBACK_CACHE_OP",
    "SEQUENCE_SHOT_OP",
    "SECONDARY_CHAIN_BUILD",
    "SECONDARY_CHAIN_INSPECT",
    "SECONDARY_CHAIN_REMOVE",
)

RIG_MODULE_KINDS = (
    "spine",
    "limb_arm",
    "limb_leg",
    "neck_head",
    "hand_fingers",
    "face_curves",
    "tail_chain",
    "ear_chain",
    "wing_chain",
)

RIG_PRESETS = ("HUMANOID_FULL", "HUMANOID_FACE_CURVES", "QUADRUPED_MODULAR", "STYLIZED_CREATURE")
DIRECT_POSE_MODES = ("AUTO_IK", "FULL_BODY_PUPPET", "LOCAL_2BONE_IK", "FK_TWIST")
SCULPT_BRUSH_KINDS = ("GRAB", "PUSH", "INFLATE", "SMOOTH")
ENVELOPE_INTERPS = ("BEZIER", "SINE", "LINEAR", "CONSTANT")
SKIN_LAYER_KINDS = ("BASE_BODY", "TWIST_RIBBON", "CURVE_DEFORM", "FACIAL_CURVE", "CORRECTIVE_PAINT")
SKIN_BLEND_MODES = ("REPLACE", "ADD", "SUBTRACT", "MULTIPLY", "MASK")
SKIN_LAYER_SUBOPS = ("SET", "REMOVE", "TOGGLE", "LIST")
DEFORMER_KINDS = ("DELTA_MUSH", "RBF_GLOBAL", "VORONOI_GLOBAL")
DEFORMER_SUBOPS = ("APPLY", "REMOVE")
STICKY_SUBOPS = ("APPLY", "RETIME", "REMOVE")
RBF_SPATIAL_KERNELS = ("THIN_PLATE", "MULTIQUADRIC", "GAUSSIAN")
CAGE_ENGINES = ("UNREAL", "GODOT", "UNITY", "THREEJS", "ALL")
CAGE_EXPORT_FORMATS = ("AGCD", "ALEMBIC", "USD", "ALL")
PLAYBACK_SUBOPS = ("BUILD", "STATUS", "SCRUB", "CLEAR")
SEQUENCE_SUBOPS = ("ADD", "UPDATE", "SWITCH", "SYNC_VSE", "REMOVE", "LIST")

RIG_MODULE_SCHEMA = obj({
    "id": text(64),
    "kind": enum(RIG_MODULE_KINDS),
    "side": enum(("CENTER", "L", "R", "BOTH")),
    "parent_bone": nullable(text(64)),
    "segments": integer(1, 16),
    "origin": nullable(vector()),
    "scale": number(0.05, 10.0),
    "bendy_segments": integer(1, 16),
    "add_ik": boolean(True),
}, required=("id", "kind"))

DRIVER_OVERRIDE_SCHEMA = obj({
    "bone": text(64),
    "data_path": text(128),
    "index": integer(-1, 3),
    "expression": text(256),
    "source_bone": nullable(text(64)),
    "source_prop": nullable(text(64)),
    "transform_type": enum(("LOC_X", "LOC_Y", "LOC_Z", "ROT_X", "ROT_Y", "ROT_Z", "SCALE_X", "SCALE_Y", "SCALE_Z")),
}, required=("bone", "data_path", "expression"))

# Brush coordinates are in world space (meters).
BRUSH_STROKE_SCHEMA = obj({
    "brush": enum(SCULPT_BRUSH_KINDS),
    "center": vector(),
    "delta": nullable(vector()),
    "radius": number(0.002, 5.0),
    "strength": number(-2.0, 2.0),
}, required=("center",))

# Control pairs are in mesh-local space (meters).
CONTROL_PAIR_SCHEMA = obj({
    "rest": vector(),
    "delta": vector(),
}, required=("rest", "delta"))

BONE_WEIGHT_ENTRY_SCHEMA = obj({
    "bone": text(64),
    "vertex_indices": array(integer(0, 2000000), 0, 50000),
    "weights": array(number(0.0, 1.0), 0, 50000),
    "uniform_weight": nullable(number(0.0, 1.0)),
}, required=("bone",))

_RAW_SCHEMA = obj({
    "operation": enum(RIG_ANIM_STUDIO_OPS, "INSPECT"),
    "armature": nullable(text(128)),
    "target_mesh": nullable(text(128)),
    "posed_target_mesh": nullable(text(128)),
    "pin_target_object": nullable(text(128)),
    "camera_object": nullable(text(128)),
    "rig_name": nullable(text(64)),
    "alias": nullable(text(64)),
    "preset": enum(RIG_PRESETS),
    "height_m": number(0.2, 10.0),
    "modules": array(RIG_MODULE_SCHEMA, 0, 32),
    "layer_name": nullable(text(64)),
    "priority": integer(-100, 1000),
    "enabled": boolean(True),
    "solo": boolean(False),
    "joint_offsets": {"type": "object", "additionalProperties": vector(), "maxProperties": 64},
    "bone_rolls_deg": {"type": "object", "additionalProperties": number(-360.0, 360.0), "maxProperties": 64},
    "delete_bones": array(text(64), 0, 64),
    "rename_bones": {"type": "object", "additionalProperties": text(64), "maxProperties": 64},
    "propagate_children": boolean(True),
    "allow_overwrite_bones": boolean(False),
    "driver_overrides": array(DRIVER_OVERRIDE_SCHEMA, 0, 32),
    "reapply": boolean(True),
    "preserve_animation": boolean(True),
    # Direct surface posing (world-space points & rays)
    "world_point": nullable(vector()),
    "ray_origin": nullable(vector()),
    "ray_direction": nullable(vector()),
    "target_world": nullable(vector()),
    "delta_xyz": nullable(vector()),
    "twist_deg": number(-360.0, 360.0),
    "pose_mode": enum(DIRECT_POSE_MODES),
    "keyframe": boolean(False),
    # Shot sculpt & sticky pin
    "sculpt_name": nullable(text(64)),
    "sticky_op": enum(STICKY_SUBOPS),
    "frame": nullable(integer(-100000, 100000)),
    "frame_start": nullable(integer(-100000, 100000)),
    "frame_end": nullable(integer(-100000, 100000)),
    "ease_in": integer(0, 240),
    "ease_out": integer(0, 240),
    "strength": number(0.0, 2.0),
    "interpolation": enum(ENVELOPE_INTERPS),
    "brush_strokes": array(BRUSH_STROKE_SCHEMA, 0, 64),
    "pin_center": nullable(vector()),
    "pin_radius": number(0.005, 5.0),
    "pin_target_world": nullable(vector()),
    "vertex_group": nullable(text(64)),
    "vertex_indices": array(integer(0, 2000000), 0, 50000),
    # Layered skinning & global deformers (control_pairs are mesh-local)
    "layer_op": enum(SKIN_LAYER_SUBOPS),
    "skin_layer_kind": enum(SKIN_LAYER_KINDS),
    "blend_mode": enum(SKIN_BLEND_MODES),
    "opacity": number(0.0, 1.0),
    "mirror_x": boolean(False),
    "bone_weights": array(BONE_WEIGHT_ENTRY_SCHEMA, 0, 128),
    "curve_object": nullable(text(128)),
    "curve_bones": array(text(64), 0, 64),
    "influence_radius": number(0.005, 5.0),
    "max_influences": integer(1, 8),
    "deformer_op": enum(DEFORMER_SUBOPS),
    "deformer_kind": enum(DEFORMER_KINDS),
    "rbf_kernel": enum(RBF_SPATIAL_KERNELS),
    "rbf_radius": number(0.005, 10.0),
    "voronoi_power": number(0.5, 8.0),
    "voronoi_neighbors": integer(1, 32),
    "smooth_iterations": integer(1, 64),
    "smooth_factor": number(0.0, 1.0),
    "control_pairs": array(CONTROL_PAIR_SCHEMA, 0, 256),
    "shape_key_name": nullable(text(64)),
    # Live cage streaming & export
    "engine": enum(CAGE_ENGINES),
    "subdiv_level": integer(0, 3),
    "pre_subsurf": boolean(True),
    "push_now": boolean(False),
    "export_format": enum(CAGE_EXPORT_FORMATS),
    "output_dir": nullable(text(512)),
    # Zero-mutation playback cache & sequence viewer
    "cache_op": enum(PLAYBACK_SUBOPS),
    "step": integer(1, 16),
    "max_cache_mb": integer(16, 4096),
    "enable_overlay": boolean(True),
    "sequence_op": enum(SEQUENCE_SUBOPS),
    "shot_name": nullable(text(64)),
    "take_name": nullable(text(64)),
    "notes": nullable(text(256)),
    "sync_markers": boolean(True),
    # Radial skirt, coat-tail, ribbon & ponytail secondary spring-bone chains + colliders
    "body_object": nullable(text(128)),
    "chain_layout": enum(SECONDARY_CHAIN_LAYOUTS, "AUTO"),
    "chain_count": integer(1, 16, 8),
    "segments_per_chain": integer(2, 8, 4),
    "spring_preset": enum(SECONDARY_SPRING_PRESET_NAMES, "BOUNCY_IDOL"),
    "add_colliders": boolean(True),
    "parent_bone": nullable(text(64)),
    "remove_all": boolean(False),
}, required=("operation",))

# Stated schema: omitted optional parameters stay absent so per-op allow-lists and partial updates
# (SHOT_SCULPT_RETIME, SEQUENCE_SHOT_OP UPDATE, etc.) never overwrite unspecified settings with defaults.
RIG_ANIM_STUDIO_SCHEMA = stated(_RAW_SCHEMA, keep=("operation",))

RIG_ANIM_ALLOWED_KEYS = {
    "INSPECT": frozenset({"armature", "target_mesh"}),
    "DIRECT_MESH_POSE": frozenset({
        "armature", "target_mesh", "world_point", "ray_origin", "ray_direction",
        "target_world", "delta_xyz", "twist_deg", "pose_mode", "keyframe", "frame",
    }),
    "SHOT_SCULPT_CAPTURE": frozenset({
        "target_mesh", "armature", "posed_target_mesh", "sculpt_name", "frame",
        "ease_in", "ease_out", "strength", "interpolation", "brush_strokes",
    }),
    "SHOT_SCULPT_RETIME": frozenset({
        "target_mesh", "sculpt_name", "frame", "ease_in", "ease_out", "strength", "interpolation", "enabled",
    }),
    "SHOT_SCULPT_REMOVE": frozenset({"target_mesh", "sculpt_name"}),
    "STICKY_PIN_APPLY": frozenset({
        "sticky_op", "target_mesh", "armature", "pin_target_object", "sculpt_name", "frame_start", "frame_end",
        "step", "ease_in", "ease_out", "strength", "interpolation", "pin_center", "pin_radius",
        "pin_target_world", "vertex_group", "vertex_indices", "enabled",
    }),
    "RIG_BLUEPRINT_BUILD": frozenset({
        "armature", "rig_name", "alias", "preset", "height_m", "modules", "preserve_animation", "allow_overwrite_bones",
    }),
    "RIG_BLUEPRINT_REBUILD": frozenset({
        "armature", "preset", "height_m", "modules", "preserve_animation", "allow_overwrite_bones",
    }),
    "RIG_REF_LAYER_ADD": frozenset({
        "armature", "layer_name", "priority", "enabled", "solo", "joint_offsets",
        "bone_rolls_deg", "delete_bones", "rename_bones", "propagate_children",
        "modules", "driver_overrides", "reapply", "preserve_animation", "allow_overwrite_bones",
    }),
    "RIG_REF_LAYER_REMOVE": frozenset({"armature", "layer_name", "reapply", "preserve_animation", "allow_overwrite_bones"}),
    "SKIN_LAYER_SET": frozenset({
        "layer_op", "target_mesh", "armature", "layer_name", "skin_layer_kind", "blend_mode", "priority",
        "enabled", "solo", "opacity", "mirror_x", "vertex_group", "bone_weights",
        "curve_object", "curve_bones", "influence_radius",
    }),
    "SKIN_LAYER_COMPILE": frozenset({"target_mesh", "armature", "max_influences"}),
    "DEFORMER_APPLY": frozenset({
        "deformer_op", "target_mesh", "deformer_kind", "rbf_kernel", "rbf_radius", "voronoi_power",
        "voronoi_neighbors", "smooth_iterations", "smooth_factor", "vertex_group",
        "control_pairs", "shape_key_name", "strength",
    }),
    "CAGE_STREAM_CONFIG": frozenset({
        "target_mesh", "enabled", "engine", "subdiv_level", "pre_subsurf", "push_now",
    }),
    "CAGE_CACHE_EXPORT": frozenset({
        "target_mesh", "engine", "subdiv_level", "pre_subsurf", "export_format",
        "frame_start", "frame_end", "step", "output_dir",
    }),
    "PLAYBACK_CACHE_OP": frozenset({
        "cache_op", "target_mesh", "frame", "frame_start", "frame_end",
        "step", "max_cache_mb", "enable_overlay",
    }),
    "SEQUENCE_SHOT_OP": frozenset({
        "sequence_op", "shot_name", "camera_object", "frame_start", "frame_end",
        "take_name", "notes", "sync_markers",
    }),
    "SECONDARY_CHAIN_BUILD": frozenset({
        "armature", "target_mesh", "body_object", "alias", "chain_layout", "chain_count",
        "segments_per_chain", "spring_preset", "add_colliders", "parent_bone",
    }),
    "SECONDARY_CHAIN_INSPECT": frozenset({"armature", "target_mesh"}),
    "SECONDARY_CHAIN_REMOVE": frozenset({"armature", "target_mesh", "remove_all"}),
}

RIG_ANIM_STUDIO_SCHEMAS = {"rig_anim_studio_ops": RIG_ANIM_STUDIO_SCHEMA}
RIG_ANIM_STUDIO_SCENE_KINDS = frozenset({"rig_anim_studio_ops"})
RIG_ANIM_STUDIO_GEOMETRY_KEEPS = ("rig_anim_studio_ops",)
RIG_ANIM_STUDIO_MUTATIONS = {
    "rig_anim_studio_ops": ("creates", "object", "armature", "mesh", "shape_key", "modifier", "action", "scene"),
}

RIG_ANIM_STUDIO_NOTES = {
    "rig_anim_studio_ops": (
        "Modular procedural rigs + curve face guides & Reference Layers preserving Blender 5.3 Action/Slot animation "
        "(RIG_BLUEPRINT_BUILD/REBUILD, RIG_REF_LAYER_ADD/REMOVE); layered bone+curve skinning (SKIN_LAYER_SET/COMPILE); "
        "global Delta Mush/RBF/Voronoi deformers (DEFORMER_APPLY, mesh-local control_pairs); selection-less direct surface "
        "posing with active-IK bridging (DIRECT_MESH_POSE, world coords); feathered rest-space Shot Sculpt & multi-frame "
        "Sticky Pin layers (SHOT_SCULPT_*, STICKY_PIN_APPLY, world brush centers); live Unreal pre-Subsurf AGCD cage "
        "streaming + portable AGCD/Alembic/USD cage export (CAGE_STREAM_CONFIG/EXPORT); zero-mutation playback cache "
        "(PLAYBACK_CACHE_OP), multi-shot sequences (SEQUENCE_SHOT_OP); and one-click radial skirt, coat-tail, ribbon & "
        "ponytail secondary spring-bone chains with thigh colliders & VRM 1.0 VRMC_springBone export "
        "(SECONDARY_CHAIN_BUILD/INSPECT/REMOVE)."
    ),
}
