# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema, constants, and stage taxonomy for Procedural Crowd Studio (NO_NUMPY_OK)."""

from ...action_schema_types import (
    ALIAS,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    stated,
    text,
)

CROWD_OPS = (
    "INSPECT",
    "CREATE_CROWD",
    "UPDATE_CROWD",
    "SIMULATE_RVO",
    "OVERRIDE_INSTANCE",
    "BAKE_ANIMATION_BANK",
    "EXPORT_CROWD",
    "REALIZE",
    "REMOVE",
)

FORMATIONS = (
    "AUDIENCE",
    "CIRCLE",
    "FOLLOW_CURVE",
    "SIDEWALK",
    "MARCH",
    "STADIUM",
    "SURFACE",
    "WEIGHT_PAINT",
    "GROUPS",
    "RVO2_SIM",
)

CLIPS = ("IDLE", "WALK", "RUN", "CHEER", "SEATED")

PALETTES = (
    "CASUAL",
    "BUSINESS",
    "STADIUM_TEAMS",
    "SUMMER",
    "MONOCHROME",
    "NIGHTLIFE",
)

PATH_END_MODES = ("WRAP", "UTURN", "STOP")
ACTOR_FORWARDS = ("NEG_Y", "POS_Y", "POS_X", "NEG_X")
ENGINES = ("UNREAL", "UNITY", "GODOT", "THREEJS", "ALL")

# Canonical Blender datablock names, custom properties, and attribute names.
CROWD_MODIFIER_NAME = "ANGELO_CROWD_SYSTEM"
CROWD_NODE_GROUP_PREFIX = "Angelo_Crowd_System"
CROWD_SPEC_PROP = "angelo_crowd_spec_v1"
CROWD_OVERRIDES_PROP = "angelo_crowd_overrides_v1"
CROWD_BANK_META_PROP = "angelo_crowd_bank_v1"
CROWD_BANK_PREFIX = "_AngeloCrowdBank_"
CROWD_MAX_POSE_VERTS_PROP = "angelo_crowd_max_pose_verts"
CROWD_EXPORT_MANIFEST = "crowd.json"

MAX_CROWD_AGENTS = 10000
MAX_RVO_AGENTS = 2000
MAX_TRAJ_SAMPLES = 2_400_000
MAX_BANK_OBJECTS = 2048
MAX_REALIZE_OBJECTS = 500

# Host mesh attribute names (id is Blender's built-in integer point id).
ATTR_SLOT = "angelo_crowd_slot"
ATTR_LANE = "angelo_crowd_lane"
ATTR_U0 = "angelo_crowd_u0"
ATTR_LATERAL = "angelo_crowd_lateral"
ATTR_PACE = "angelo_crowd_pace"
ATTR_PHASE = "angelo_crowd_phase"
ATTR_RATE = "angelo_crowd_rate"
ATTR_STRIDE = "angelo_crowd_stride"
ATTR_BANK = "angelo_crowd_bank"
ATTR_POSES = "angelo_crowd_poses"
ATTR_REST_BANK = "angelo_crowd_rest_bank"
ATTR_REST_POSES = "angelo_crowd_rest_poses"
ATTR_REST_RATE = "angelo_crowd_rest_rate"
ATTR_THIN = "angelo_crowd_thin"
ATTR_LANE_CYCLIC = "angelo_crowd_lane_cyclic"
ATTR_YAW = "angelo_crowd_yaw"
ATTR_ROT = "angelo_crowd_rot"
ATTR_SCALE = "angelo_crowd_scale"
ATTR_FACE = "angelo_crowd_face"
ATTR_HIDDEN = "angelo_crowd_hidden"
ATTR_TEAM = "angelo_crowd_team"
ATTR_SEED = "angelo_crowd_seed"
ATTR_SKIN = "angelo_crowd_skin"
ATTR_TOP = "angelo_crowd_top"
ATTR_BOTTOM = "angelo_crowd_bottom"
ATTR_CLIP_IDX = "angelo_crowd_clip_idx"
ATTR_ACTOR_IDX = "angelo_crowd_actor_idx"

# Trajectory mesh point attribute names.
ATTR_TYAW = "angelo_crowd_tyaw"
ATTR_TDIST = "angelo_crowd_tdist"
ATTR_TREST = "angelo_crowd_trest"

# Motion mode integer enum consumed by Geometry Nodes.
MOTION_STATIC = 0
MOTION_LINEAR = 1
MOTION_PATH = 2
MOTION_TRAJECTORY = 3

# Default clip pose counts (sampled at j / K for j = 0..K-1 for hitch-free loops).
CLIP_POSE_COUNTS = {
    "WALK": 24,
    "RUN": 16,
    "CHEER": 24,
    "IDLE": 36,
    "SEATED": 36,
}

# Default motion clip per formation when the caller leaves ``clip`` omitted.
DEFAULT_CLIP_FOR_FORMATION = {
    "AUDIENCE": "IDLE",
    "CIRCLE": "IDLE",
    "FOLLOW_CURVE": "WALK",
    "SIDEWALK": "WALK",
    "MARCH": "WALK",
    "STADIUM": "CHEER",
    "SURFACE": "IDLE",
    "WEIGHT_PAINT": "IDLE",
    "GROUPS": "IDLE",
    "RVO2_SIM": "WALK",
}

DEFAULT_ACCENT_FOR_FORMATION = {
    "AUDIENCE": "CHEER",
    "CIRCLE": "CHEER",
    "FOLLOW_CURVE": "WALK",
    "SIDEWALK": "WALK",
    "MARCH": "WALK",
    "STADIUM": "SEATED",
    "SURFACE": "CHEER",
    "WEIGHT_PAINT": "CHEER",
    "GROUPS": "CHEER",
    "RVO2_SIM": "WALK",
}

# Defaults applied ONLY on CREATE_CROWD; UPDATE_CROWD preserves every omitted field.
CREATE_DEFAULTS = {
    "formation": "AUDIENCE",
    "count": 80,
    "seed": 42,
    "actors": "",
    "actor_forward": "POS_Y",
    "surface": "",
    "weight_group": "",
    "path": "",
    "path_end": "WRAP",
    "focus": "",
    "goals": [],
    "obstacles": "",
    "rows": 8,
    "columns": 10,
    "spacing_x": 1.15,
    "spacing_y": 1.25,
    "radius": 6.0,
    "thickness": 3.5,
    "arc_deg": 360.0,
    "tier_rise": 0.55,
    "fill": 1.0,
    "max_slope_deg": 28.0,
    "clip": None,
    "accent_clip": None,
    "accent_ratio": 0.2,
    "speed": 1.35,
    "agent_radius": 0.35,
    "jitter": 0.25,
    "phase_jitter": 1.0,
    "frame_start": 1,
    "frame_end": 120,
    "teams": 1,
    "palette": "CASUAL",
    "cull": True,
    "cull_render": False,
    "cull_distance": 0.0,
    "cull_camera": "",
    "lod_near": 25.0,
    "lod_far": 65.0,
    "viewport_fraction": 1.0,
    "team_ratio": 0.65,
    "scale_jitter": 0.08,
    "group_size": 4,
    "max_pick_distance": 1.5,
}

# Dirtiness stages for selective UPDATE_CROWD recomputation.
STAGE_BY_PARAM = {
    "actors": "BANK",
    "actor_forward": "BANK",
    "clip": "BANK",
    "accent_clip": "BANK",
    "formation": "LAYOUT",
    "count": "LAYOUT",
    "seed": "LAYOUT",
    "surface": "LAYOUT",
    "weight_group": "LAYOUT",
    "path": "LAYOUT",
    "path_end": "LAYOUT",
    "rows": "LAYOUT",
    "columns": "LAYOUT",
    "spacing_x": "LAYOUT",
    "spacing_y": "LAYOUT",
    "radius": "LAYOUT",
    "thickness": "LAYOUT",
    "arc_deg": "LAYOUT",
    "tier_rise": "LAYOUT",
    "fill": "LAYOUT",
    "max_slope_deg": "LAYOUT",
    "jitter": "LAYOUT",
    "group_size": "LAYOUT",
    "accent_ratio": "LOOK",
    "phase_jitter": "LOOK",
    "scale_jitter": "LOOK",
    "teams": "LOOK",
    "team_ratio": "LOOK",
    "palette": "LOOK",
    "goals": "SIM",
    "obstacles": "SIM",
    "speed": "SIM",
    "agent_radius": "SIM",
    "frame_start": "SIM",
    "frame_end": "SIM",
    "focus": "VIEW",
    "cull": "VIEW",
    "cull_render": "VIEW",
    "cull_distance": "VIEW",
    "cull_camera": "VIEW",
    "lod_near": "VIEW",
    "lod_far": "VIEW",
    "viewport_fraction": "VIEW",
}


def _clearable_ref(limit=64):
    return {"oneOf": [{"type": "null"}, {"const": ""}, text(limit)]}


def clean_crowd_name(raw, fallback="Angelo_Crowd", max_len=56):
    """Sanitize a crowd object name without mutating valid names like ``CityCrowd.001``."""
    cleaned = "".join(ch for ch in str(raw or "") if ch >= " " and ch != "\x7f").strip()
    if not cleaned:
        cleaned = str(fallback or "Angelo_Crowd")
    return cleaned[:max_len]


# Every optional field is nullable and stripped of defaults via stated(..., keep=("operation",))
# so UPDATE_CROWD never overwrites omitted parameters with schema defaults.
CROWD_STUDIO_SCHEMA = stated(
    obj(
        {
            "operation": enum(CROWD_OPS, "INSPECT"),
            "crowd": nullable(text(64)),
            "crowd_name": nullable(text(64)),
            "alias": ALIAS,
            "formation": nullable(enum(FORMATIONS)),
            "count": nullable(integer(1, MAX_CROWD_AGENTS)),
            "seed": nullable(integer(0, 100000)),
            # Sources ("" or null clears reference on UPDATE_CROWD)
            "actors": _clearable_ref(64),
            "actor_forward": nullable(enum(ACTOR_FORWARDS)),
            "surface": _clearable_ref(64),
            "weight_group": _clearable_ref(64),
            "path": _clearable_ref(64),
            "path_end": nullable(enum(PATH_END_MODES)),
            "focus": _clearable_ref(64),
            "goals": nullable(array(text(64), 0, 16)),
            "obstacles": _clearable_ref(64),
            # Layout
            "rows": nullable(integer(1, 500)),
            "columns": nullable(integer(1, 500)),
            "spacing_x": nullable(number(0.3, 20.0)),
            "spacing_y": nullable(number(0.3, 20.0)),
            "radius": nullable(number(0.5, 1000.0)),
            "thickness": nullable(number(0.0, 500.0)),
            "arc_deg": nullable(number(1.0, 360.0)),
            "tier_rise": nullable(number(0.0, 3.0)),
            "fill": nullable(number(0.0, 1.0)),
            "max_slope_deg": nullable(number(5.0, 60.0)),
            "group_size": nullable(integer(2, 8)),
            # Motion
            "clip": nullable(enum(CLIPS)),
            "accent_clip": nullable(enum(CLIPS)),
            "accent_ratio": nullable(number(0.0, 1.0)),
            "speed": nullable(number(0.0, 10.0)),
            "agent_radius": nullable(number(0.15, 2.0)),
            "jitter": nullable(number(0.0, 1.0)),
            "phase_jitter": nullable(number(0.0, 1.0)),
            "scale_jitter": nullable(number(0.0, 0.35)),
            "frame_start": nullable(integer(0, 100000)),
            "frame_end": nullable(integer(1, 100000)),
            # Look & view
            "teams": nullable(integer(1, 8)),
            "team_ratio": nullable(number(0.0, 1.0)),
            "palette": nullable(enum(PALETTES)),
            "cull": nullable(boolean(True)),
            "cull_render": nullable(boolean(False)),
            "cull_distance": nullable(number(0.0, 10000.0)),
            "cull_camera": _clearable_ref(64),
            "lod_near": nullable(number(0.0, 10000.0)),
            "lod_far": nullable(number(0.0, 10000.0)),
            "viewport_fraction": nullable(number(0.01, 1.0)),
            # Individual override / realize selection
            "agent_id": nullable(integer(0, 2147483647)),
            "agent_ids": nullable(array(integer(0, 2147483647), 0, MAX_REALIZE_OBJECTS)),
            "at_location": nullable(array(number(-1e6, 1e6), 3, 3)),
            "max_pick_distance": nullable(number(0.05, 50.0)),
            "actor_index": nullable(integer(0, 63)),
            "rotation_deg": nullable(array(number(-360.0, 360.0), 3, 3)),
            "scale": nullable(number(0.1, 10.0)),
            "hidden": nullable(boolean(False)),
            "team": nullable(integer(0, 8)),
            "top_color": nullable(array(number(0.0, 1.0), 4, 4)),
            "clear_override": nullable(boolean(False)),
            # Export / realize
            "output_dir": nullable(text(512)),
            "engine": nullable(enum(ENGINES)),
            "overwrite": nullable(boolean(False)),
            "include_vat": nullable(boolean(True)),
            "dry_run": nullable(boolean(False)),
        },
        required=("operation",),
    ),
    keep=("operation",),
)

CROWD_STUDIO_SCHEMAS = {"crowd_studio_ops": CROWD_STUDIO_SCHEMA}
CROWD_STUDIO_SCENE_KINDS = frozenset({"crowd_studio_ops"})
CROWD_STUDIO_GEOMETRY_KEEPS = ("crowd_studio_ops",)
CROWD_STUDIO_MUTATIONS = {
    "crowd_studio_ops": ("creates", "object", "mesh", "curve", "collection", "modifier", "material"),
}

CROWD_STUDIO_NOTES = {
    "crowd_studio_ops": (
        "Procedural Crowd Studio (cross-platform Blender 5.3 compiled C++ Geometry Nodes + Metal/CUDA/HIP/oneAPI/C++ "
        "RVO2, zero Python frame handlers, up to 10,000 instanced agents / 2,000 RVO2 agents). Supports 10 formations "
        "(AUDIENCE, CIRCLE, FOLLOW_CURVE, SIDEWALK from roads_facades_ops, MARCH, STADIUM, SURFACE, WEIGHT_PAINT, "
        "GROUPS, RVO2_SIM), built-in articulated 2-bone IK looping actors or custom rigged collections, foot-locked "
        "stride phase offsets, Teams/wardrobe Instancer shaders, camera frustum culling & 3-tier LOD, keyed per-agent "
        "OVERRIDE_INSTANCE, REALIZE, and engine-ready EXPORT_CROWD (glTF + VAT + binary tracks)."
    ),
}
