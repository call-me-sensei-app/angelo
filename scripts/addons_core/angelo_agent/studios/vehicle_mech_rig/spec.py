# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``vehicle_mech_rig_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

VEHICLE_MECH_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "AUTO_RIG",
    "ASSIGN_ROLES",
    "BAKE_DRIVE",
    "ADD_MECHANISM",
    "VALIDATE_ENGINE",
)
MECHANISM_TYPES = ("PISTON", "GEAR", "TREAD", "LINKAGE", "CABLE")
ENGINE_TARGETS = ("UE5_CHAOS", "UNITY", "GODOT")
RECEIPT_MODES = ("SUMMARY", "FULL")

VEHICLE_MECH_SCHEMA = obj(
    {
        "operation": enum(VEHICLE_MECH_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "part_objects": array(text(64), 0, 128, []),
        "rig_name": text(64, "Angelo_Vehicle_Rig"),
        "role_overrides": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": text(64),
            "maxProperties": 64,
        },
        "path_object": nullable(text(64)),
        "ground_object": nullable(text(64)),
        "frame_start": integer(-100000, 100000, 1),
        "frame_end": integer(-100000, 100000, 120),
        "substeps": integer(1, 8, 2),
        "max_steer_deg": number(5.0, 65.0, 35.0),
        "suspension_travel_m": number(0.01, 2.0, 0.18),
        "body_roll_gain": number(0.0, 3.0, 0.35),
        "mechanism_type": enum(MECHANISM_TYPES, "PISTON"),
        "source_object": nullable(text(64)),
        "driven_object": nullable(text(64)),
        "teeth_source": integer(4, 512, 20),
        "teeth_driven": integer(4, 512, 40),
        "link_count": integer(4, 256, 36),
        "slack_m": number(0.0, 10.0, 0.25),
        "engine_target": enum(ENGINE_TARGETS, "UE5_CHAOS"),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

VEHICLE_MECH_SCHEMAS = {"vehicle_mech_rig_ops": VEHICLE_MECH_SCHEMA}
VEHICLE_MECH_SCENE_KINDS = {"vehicle_mech_rig_ops"}
VEHICLE_MECH_MUTATIONS = {
    "vehicle_mech_rig_ops": ("scene", "object", "armature", "animation", "constraints"),
}
VEHICLE_MECH_GEOMETRY_KEEPS = frozenset()
VEHICLE_MECH_NOTES = {
    "vehicle_mech_rig_ops": (
        "Use for 1-click automated vehicle rigging (Ackermann steering, terrain-raycast suspension, body roll/pitch, "
        "subframe-integrated per-wheel slip-free rolling, UE5 Chaos/Unity/Godot validation) and mechanical link kits "
        "(hydraulic pistons, phase-exact involute gear trains, tank treads/belts, 4-bar linkages, slack cables) · "
        "Not for humanoid/creature rigging -> rig_auto or creature_rig_ops."
    ),
}

__all__ = (
    "ENGINE_TARGETS",
    "MECHANISM_TYPES",
    "VEHICLE_MECH_GEOMETRY_KEEPS",
    "VEHICLE_MECH_MUTATIONS",
    "VEHICLE_MECH_NOTES",
    "VEHICLE_MECH_OPS",
    "VEHICLE_MECH_SCENE_KINDS",
    "VEHICLE_MECH_SCHEMA",
    "VEHICLE_MECH_SCHEMAS",
)
