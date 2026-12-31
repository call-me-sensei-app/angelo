# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed contract for ``proc_motion_ops`` (Entry #3 + Entry #14 Traversal, pure stdlib, NO_NUMPY_OK)."""

from ...action_schema_types import array, enum, integer, number, obj, text

PROC_MOTION_OPERATIONS = (
    "INSPECT",
    "LIST_BANK",
    "GENERATE_GAIT",
    "COMPOSE_GESTURE",
    "COMPOSE_TRAVERSAL",
    "APPLY_BANK_CLIP",
    "SOLVE_SPARSE_POSES",
)

PROC_MOTION_TERRAIN_MODES = ("FLAT", "AUTO_SCENE", "OBJECTS")
PROC_MOTION_TRAVERSAL_SEGMENTS = ("arrive", "walk", "run", "sprint", "stairs", "jump", "turn", "pause")
PROC_MOTION_GESTURE_EVENTS = (
    "look",
    "nod",
    "shake",
    "bow",
    "shift",
    "wave",
    "arm",
    "squat",
    "walk",
    "rotate",
    "blink",
    "smile",
)

PROC_MOTION_READ_ONLY_OPS = frozenset({"INSPECT", "LIST_BANK"})

_POINT_23 = array(number(-1e5, 1e5), 2, 3)
_POINT_OR_OBJ = {"oneOf": [_POINT_23, text(128)]}
_BOOL = {"type": "boolean"}

STAIR_SPEC_SCHEMA = obj({
    "start": _POINT_OR_OBJ,
    "end": _POINT_OR_OBJ,
    "direction": _POINT_23,
    "heading_deg": {"type": "number", "minimum": -360.0, "maximum": 360.0, "description": "Compass azimuth deg (0=+Y, 90=+X, 180=-Y)."},
    "steps": integer(1, 200),
    "tread": number(0.15, 2.0),
    "rise": number(-0.5, 0.5),
    "width": number(0.4, 20.0),
    "landing_length": number(0.0, 20.0),
})

PLATFORM_SPEC_SCHEMA = obj({
    "center": _POINT_OR_OBJ,
    "size": array(number(0.1, 200.0), 1, 2),
    "z": number(-1000.0, 1000.0),
})

RAMP_SPEC_SCHEMA = obj({
    "start": _POINT_OR_OBJ,
    "end": _POINT_OR_OBJ,
    "width": number(0.4, 20.0),
})

TRAVERSAL_SEGMENT_SCHEMA = obj({
    "kind": enum(PROC_MOTION_TRAVERSAL_SEGMENTS),
    "gait": enum(("auto", "walk", "run", "sprint")),
    "waypoints": array(_POINT_OR_OBJ, 1, 128),
    "arrival_seconds": number(0.35, 60.0),
    "seconds": number(0.1, 60.0),
    "speed": number(0.5, 6.5),
    "stop_at_end": _BOOL,
    "stairs": {"oneOf": [STAIR_SPEC_SCHEMA, array(STAIR_SPEC_SCHEMA, 1, 16)]},
    "platform": PLATFORM_SPEC_SCHEMA,
    "ramp": RAMP_SPEC_SCHEMA,
    "target": _POINT_OR_OBJ,
    "landing": _POINT_OR_OBJ,
    "start": _POINT_OR_OBJ,
    "position": _POINT_OR_OBJ,
    "look_at": _POINT_OR_OBJ,
    "yaw_deg": {"type": "number", "minimum": -360.0, "maximum": 360.0, "description": "Compass azimuth deg (0=+Y, 90=+X, 180=-Y)."},
    "apex_clearance": number(0.05, 3.0),
    "prep_seconds": number(0.05, 2.0),
    "land_seconds": number(0.05, 2.0),
    "style": enum(("AUTO", "RUNNING_LEAP", "STANDING_JUMP", "DROP_DOWN")),
}, required=("kind",))

GESTURE_EVENT_SCHEMA = obj({
    "kind": enum(PROC_MOTION_GESTURE_EVENTS),
    "at": number(0.0, 60.0),
    "duration": number(0.05, 60.0),
    "yaw": number(-180.0, 180.0),
    "pitch": number(-90.0, 90.0),
    "roll": number(-90.0, 90.0),
    "amount": number(-180.0, 180.0),
    "cycles": number(1.0, 10.0),
    "side": enum(("left", "right")),
    "size": number(0.0, 3.0),
    "lift": number(-180.0, 180.0),
    "spread": number(-180.0, 180.0),
    "bend": number(-180.0, 180.0),
    "twist": number(-180.0, 180.0),
    "wrist": number(-180.0, 180.0),
    "depth": number(0.0, 1.0),
    "count": number(1.0, 32.0),
    "stride": number(0.05, 2.0),
    "joint": integer(0, 86),
    "xyz": array(number(-180.0, 180.0), 3, 3),
}, required=("kind", "at", "duration"))

PROC_MOTION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["operation"],
    "properties": {
        "operation": enum(PROC_MOTION_OPERATIONS),
        "target": {"type": "string", "description": "Target humanoid armature name (optional for source-only clip or read-only ops)."},
        "clip_id": {"type": "string", "description": "Curated MIT bank clip id (for APPLY_BANK_CLIP or LIST_BANK detail)."},
        "query": {"type": "string", "description": "Search filter for LIST_BANK."},
        "group": {"type": "string", "description": "Group filter for LIST_BANK (ALL, Moving, Kitchen)."},
        "with_props_only": _BOOL,
        "gait": enum(("auto", "walk", "run", "sprint")),
        "speed": number(0.5, 6.5),
        "seconds": number(0.1, 60.0),
        "arrival_seconds": {
            "type": "number",
            "minimum": 0.35,
            "maximum": 60.0,
            "description": "Exact target arrival duration along curved world-space waypoints.",
        },
        "stop_at_end": {"type": "boolean", "description": "Decelerate and plant both feet cleanly on the final waypoint."},
        "fps": number(12.0, 120.0),
        "seed": integer(0, 2_000_000_000),
        "loop": _BOOL,
        "in_place": _BOOL,
        "curve_points": array(_POINT_23, 2, 128),
        "waypoints": {
            "type": "array",
            "items": _POINT_OR_OBJ,
            "minItems": 2,
            "maxItems": 128,
            "description": "Blender world [x, y] / [x, y, z] coordinates or scene object/marker names for curved arrival.",
        },
        "segments": {
            "type": "array",
            "items": TRAVERSAL_SEGMENT_SCHEMA,
            "minItems": 1,
            "maxItems": 32,
            "description": "Ordered traversal segments (arrive, stairs, jump, turn, pause) for COMPOSE_TRAVERSAL.",
        },
        "terrain_mode": {
            "type": "string",
            "enum": list(PROC_MOTION_TERRAIN_MODES),
            "description": "Terrain foot placement mode: FLAT, AUTO_SCENE (BVHTree on scene meshes), or OBJECTS (ground_objects).",
        },
        "ground_objects": {
            "type": "array",
            "items": text(128),
            "minItems": 0,
            "maxItems": 64,
            "description": "Explicit Blender mesh names queried via BVHTree for stairs/slopes/platforms.",
        },
        "exclude_objects": {
            "type": "array",
            "items": text(128),
            "minItems": 0,
            "maxItems": 64,
            "description": "Mesh names ignored during AUTO_SCENE terrain BVHTree raycasting.",
        },
        "stairs": array(STAIR_SPEC_SCHEMA, 0, 16),
        "platforms": array(PLATFORM_SPEC_SCHEMA, 0, 16),
        "ramps": array(RAMP_SPEC_SCHEMA, 0, 16),
        "base_z": number(-1000.0, 1000.0),
        "player_profile": enum(("FPS_STANDARD", "THIRD_PERSON", "PLATFORMER")),
        "start_position": _POINT_23,
        "start_heading_deg": {"type": "number", "minimum": -360.0, "maximum": 360.0, "description": "Initial compass azimuth deg (0=+Y, 90=+X, 180=-Y)."},
        "label": text(64),
        "events": array(GESTURE_EVENT_SCHEMA, 1, 32),
        "auto_blink": _BOOL,
        "key_frames": array(integer(-100000, 100000), 3, 21),
        "strength": number(0.0, 1.0),
        "use_network": _BOOL,
        "start_frame": integer(-100000, 100000),
        "root_motion": {"oneOf": [_BOOL, enum(("KEEP", "IN_PLACE", "ROOT"))]},
        "plant_feet": _BOOL,
        "emit_footsteps": {"type": "boolean", "description": "Emit owned Angelo_CharStep_* timeline markers on the scene FPS clock."},
        "dry_run": {"type": "boolean", "description": "Compile and audit without mutating any Blender objects or actions."},
        "layer_mode": enum(("REPLACE", "OFFSET", "SOURCE_ONLY")),
        "create_props": _BOOL,
        "apply_facial": _BOOL,
        "facial_mesh": text(128),
        "action_name": text(128),
    },
}

PROC_MOTION_SCHEMAS = {"proc_motion_ops": PROC_MOTION_SCHEMA}
PROC_MOTION_SCENE_KINDS = frozenset({"proc_motion_ops"})
PROC_MOTION_MUTATIONS = {"proc_motion_ops": ("scene", "object", "armature", "animation")}
PROC_MOTION_GEOMETRY_KEEPS = frozenset()
PROC_MOTION_NOTES = {
    "proc_motion_ops": (
        "Zero-download pure-NumPy procedural humanoid locomotion (walk/run/sprint + exact-arrival curved waypoints, "
        "loop, in-place), multi-segment terrain/stair/ballistic-jump choreography (COMPOSE_TRAVERSAL with Blender "
        "BVHTree foot placement, riser clearance, centripetal turn lean, Traversal Critic & footstep markers), "
        "declarative timed gesture composer, 15 curated MIT full-body motion bank clips with prop tracks, and "
        "planted-foot sparse Pose Connector solver retargeting via motion_clip -> motion_plant across macOS/Windows/Linux."
    ),
}
