# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed action contract for Game Level Design & Greybox Blockout Toolkit (NO_NUMPY_OK)."""

from ...action_schema_types import ALIAS, POINTER, array, boolean, enum, nullable, number, obj, text
from .traversal import PLAYER_METRIC_PROFILES

BLOCKOUT_ACTIONS = (
    "INSPECT",
    "SET_PLAYER_METRICS",
    "SPAWN_SCALE_DUMMY",
    "CHECK_TRAVERSAL",
    "CREATE_SHAPE",
    "UPDATE_SHAPE",
    "BAKE_SHAPE",
    "RESTORE_LIVE_SHAPE",
    "SET_VOLUME_ROLE",
    "SYNC_BOOLEANS",
    "APPLY_GRID_MATERIAL",
    "PLACE_MARKER",
    "CREATE_FLOW_PATH",
    "CALIBRATE_FLOORPLAN",
    "TOGGLE_OVERLAY",
)

LD_SHAPES = (
    "RAMP",
    "STAIRS_STRAIGHT",
    "STAIRS_CURVED",
    "STAIRS_SPIRAL",
    "ARCH",
    "BARREL_VAULT",
    "DOME",
    "TIERED_ARC",
    "MITRED_ROOM",
    "RAILING",
    "LADDER",
    "RIVER_CANAL",
)

LD_CATEGORIES = (
    "FLOOR",
    "WALL",
    "COVER",
    "CLIMBABLE",
    "HAZARD",
    "INTERACTIVE",
    "LANDMARK",
    "TRIGGER",
)

LD_CATEGORY_COLORS = {
    "FLOOR": (0.48, 0.50, 0.54, 1.0),
    "WALL": (0.66, 0.67, 0.70, 1.0),
    "COVER": (0.28, 0.52, 0.76, 1.0),
    "CLIMBABLE": (0.88, 0.68, 0.16, 1.0),
    "HAZARD": (0.82, 0.22, 0.20, 1.0),
    "INTERACTIVE": (0.24, 0.72, 0.42, 1.0),
    "LANDMARK": (0.62, 0.36, 0.80, 1.0),
    "TRIGGER": (0.18, 0.76, 0.78, 0.45),
}

VOLUME_ROLES = ("SOLID", "CUTTER", "ROOM", "NONE")

MARKER_TYPES = (
    "PLAYER_SPAWN",
    "CHECKPOINT",
    "ENEMY_SPAWN",
    "LOOT",
    "TRIGGER_VOLUME",
    "OBJECTIVE",
    "COVER_NODE",
    "WAYPOINT",
)

OVERLAY_MODES = ("OFF", "WALKABILITY", "JUMP_ARC", "MARKERS", "ALL")

PLAYER_PROFILES = tuple(PLAYER_METRIC_PROFILES.keys()) + ("CUSTOM",)

_VEC3 = array(number(-10000.0, 10000.0), 3, 3)

LEVEL_BLOCKOUT_OPS_SCHEMA = obj({
    "action": enum(BLOCKOUT_ACTIONS),
    "target": nullable(POINTER),
    "target_b": nullable(POINTER),
    "targets": array(POINTER, 0, 64, []),
    "name": text(64, default="LD_Blockout"),
    "alias": ALIAS,
    # Player Metrics & Traversal
    "player_profile": enum(PLAYER_PROFILES, default="FPS_STANDARD"),
    "metrics_json": nullable(text(4096)),
    "point_a": nullable(_VEC3),
    "point_b": nullable(_VEC3),
    "sprinting": boolean(False),
    "ceiling_z": nullable(number(-10000.0, 10000.0)),
    "continuous_surface": boolean(False),
    # Parametric Shapes
    "shape": enum(LD_SHAPES, default="RAMP"),
    "width": number(0.05, 500.0, default=3.0),
    "depth": number(0.05, 500.0, default=4.0),
    "height": number(0.05, 250.0, default=2.0),
    "thickness": number(0.02, 50.0, default=0.30),
    "radius": number(0.1, 250.0, default=2.5),
    "inner_radius": number(0.0, 240.0, default=0.8),
    "arc_deg": number(15.0, 720.0, default=180.0),
    "segments": number(3, 128, default=16),
    "step_count": number(0, 200, default=0),
    "lock_to_max_slope": boolean(True),
    "generate_ramp_collision": boolean(True),
    "cut_floor_above": boolean(False),
    "hollow": boolean(True),
    "path_points_json": nullable(text(32768)),
    "location": array(number(-10000.0, 10000.0), 3, 3, [0.0, 0.0, 0.0]),
    "rotation_z_deg": number(-360.0, 360.0, default=0.0),
    # Booleans & Grid Material
    "volume_role": enum(VOLUME_ROLES, default="SOLID"),
    "category": enum(LD_CATEGORIES, default="FLOOR"),
    "unit_scale": number(0.1, 10.0, default=1.0),
    "grid_subdivisions": number(1, 8, default=4),
    # Markers, Flow Paths, Floorplan Calibration & Overlays
    "marker_type": enum(MARKER_TYPES, default="PLAYER_SPAWN"),
    "marker_tag": nullable(text(64)),
    "marker_meta_json": nullable(text(8192)),
    "target_distance_m": number(0.05, 10000.0, default=10.0),
    "overlay_mode": enum(OVERLAY_MODES, default="WALKABILITY"),
})

LEVEL_BLOCKOUT_SCHEMAS = {"level_blockout_ops": LEVEL_BLOCKOUT_OPS_SCHEMA}
LEVEL_BLOCKOUT_SCENE_KINDS = frozenset({"level_blockout_ops"})
LEVEL_BLOCKOUT_CREATE_KINDS = frozenset()
LEVEL_BLOCKOUT_GEOMETRY_KEEPS = frozenset()
LEVEL_BLOCKOUT_MUTATIONS = {
    "level_blockout_ops": ("scene", "object", "mesh", "curve", "materials", "modifiers", "collections"),
}
LEVEL_BLOCKOUT_CREATES = {
    "level_blockout_ops": ["object", "mesh", "curve", "material", "collection"],
}
LEVEL_BLOCKOUT_NOTES = {
    "level_blockout_ops": (
        "Game Level Design & Greybox Blockout Toolkit (single multiplexed verb): "
        "SET_PLAYER_METRICS/SPAWN_SCALE_DUMMY/CHECK_TRAVERSAL (FPS_STANDARD/THIRD_PERSON/PLATFORMER/CUSTOM "
        "with WALKABLE/STEP_UP/JUMPABLE/MANTLE/TOO_STEEP/UNREACHABLE verdicts), CREATE_SHAPE/UPDATE_SHAPE/"
        "BAKE_SHAPE/RESTORE_LIVE_SHAPE (12 metric-locked parametric LD shapes + auto Ramp Collision proxies), "
        "SET_VOLUME_ROLE/SYNC_BOOLEANS (auto-healing Solid/Cutter/Room MANIFOLD Booleans), "
        "APPLY_GRID_MATERIAL (EEVEE=Cycles triplanar PingPong metric grid in 8 semantic LD categories), "
        "PLACE_MARKER/CREATE_FLOW_PATH (glTF extras.angelo_ld_marker across UE5/Unity/Godot/Three.js), "
        "CALIBRATE_FLOORPLAN, and TOGGLE_OVERLAY."
    ),
}
LEVEL_BLOCKOUT_ERGONOMIC_ENUMS = {
    "level_blockout_ops": {
        "action": frozenset(BLOCKOUT_ACTIONS),
        "player_profile": frozenset(PLAYER_PROFILES),
        "shape": frozenset(LD_SHAPES),
        "volume_role": frozenset(VOLUME_ROLES),
        "category": frozenset(LD_CATEGORIES),
        "marker_type": frozenset(MARKER_TYPES),
        "overlay_mode": frozenset(OVERLAY_MODES),
    },
}


def validate_blockout_params(params):
    """Pure-Python contract validation for ``level_blockout_ops``."""
    import json

    act = str(params.get("action") or "").upper()
    if act not in BLOCKOUT_ACTIONS:
        raise ValueError(f"Unsupported level_blockout_ops action: {act!r}")
    if act == "CHECK_TRAVERSAL":
        if params.get("point_a") is None and params.get("target") is None:
            raise ValueError("CHECK_TRAVERSAL requires point_a+point_b or target+target_b")
        if params.get("point_a") is not None and params.get("point_b") is None:
            raise ValueError("CHECK_TRAVERSAL with point_a also requires point_b")
        if params.get("target") is not None and params.get("target_b") is None and params.get("point_b") is None:
            raise ValueError("CHECK_TRAVERSAL with target requires target_b or point_b")
    elif act in ("UPDATE_SHAPE", "BAKE_SHAPE", "RESTORE_LIVE_SHAPE", "SET_VOLUME_ROLE"):
        if params.get("target") is None and not params.get("targets"):
            raise ValueError(f"{act} requires target or targets")
    elif act == "CALIBRATE_FLOORPLAN":
        if params.get("target") is None:
            raise ValueError("CALIBRATE_FLOORPLAN requires target floorplan image Empty or Plane")
        if params.get("point_a") is None or params.get("point_b") is None:
            raise ValueError("CALIBRATE_FLOORPLAN requires point_a and point_b reference points")
    for jf in ("metrics_json", "path_points_json", "marker_meta_json"):
        raw = params.get(jf)
        if raw is not None and str(raw).strip():
            try:
                json.loads(raw)
            except (ValueError, TypeError) as err:
                raise ValueError(f"{jf} is invalid JSON: {err}") from None
    return params


def level_blockout_references(kind, params):
    if kind != "level_blockout_ops":
        return []
    refs = list(params.get("targets") or ())
    for k in ("target", "target_b"):
        if params.get(k) is not None:
            refs.append(params[k])
    return refs
