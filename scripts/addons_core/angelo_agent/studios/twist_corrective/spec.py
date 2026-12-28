# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``twist_corrective_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text, vector

TWIST_CORRECTIVE_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "PLAN",
    "BUILD_TWIST",
    "ADOPT_TWIST",
    "SMOOTH_RAMP",
    "BUILD_CORRECTIVES",
    "VALIDATE_DEFORM",
    "BAKE",
    "REMOVE",
)

LIMB_KINDS = ("FOREARM", "UPPER_ARM", "THIGH", "SHIN", "ALL")
SIDE_KINDS = ("L", "R", "BOTH")
TWIST_MODES = ("AUTO", "DISTAL", "PROXIMAL", "BOTH")
TWIST_BASIS_KINDS = ("LINEAR", "SMOOTHSTEP")
RAMP_MODES = ("AUTO", "FULL", "SEAM")
SOLVER_KINDS = ("AUTO", "NUMPY", "PURE_PYTHON")
NAMING_KINDS = ("AUTO", "UE5", "PARENT_STYLE")
ENGINE_KINDS = ("UE5", "UNITY", "GODOT", "GLTF")
REMOVE_SCOPES = ("ALL", "TWIST", "CORRECTIVES")
RECEIPT_MODES = ("SUMMARY", "FULL")

CORRECTIVE_PRESETS = (
    "HIP_GLUTE",
    "HIP_FRONT_CROTCH",
    "SHOULDER_DELTOID",
    "SHOULDER_AXILLA",
    "ELBOW",
    "KNEE",
    "WRIST",
    "FULL_BODY",
    "CUSTOM",
)

CUSTOM_CORRECTIVE_SCHEMA = obj(
    {
        "name": nullable(text(64)),
        "parent": text(64),
        "proximal": text(64),
        "distal": text(64),
        "trigger_vector": nullable(vector()),
        "use_current_pose": boolean(False),
        "inner_deg": number(5.0, 170.0, 90.0),
        "outer_deg": number(5.0, 175.0, 25.0),
        "push": number(0.0, 1.0, 0.15),
        "push_scale": number(0.0, 0.5, 0.0),
        "push_direction": nullable(vector()),
        "radius_m": nullable(number(0.005, 1.0)),
    },
    required=("parent", "proximal", "distal"),
)

TWIST_CORRECTIVE_SCHEMA = obj(
    {
        "operation": enum(TWIST_CORRECTIVE_OPS, "INSPECT"),
        "armature": nullable(text(128)),
        "meshes": array(text(128), 0, 32, []),
        "limbs": array(enum(LIMB_KINDS, "FOREARM"), 0, 8, []),
        "sides": array(enum(SIDE_KINDS, "BOTH"), 0, 3, []),
        # Twist chain parameters
        "twist_count": nullable(integer(2, 6)),
        "twist_mode": enum(TWIST_MODES, "AUTO"),
        "design_twist_deg": number(15.0, 170.0, 80.0),
        "radius_retention": number(0.80, 0.995, 0.97),
        "basis": enum(TWIST_BASIS_KINDS, "LINEAR"),
        "ramp_mode": enum(RAMP_MODES, "AUTO"),
        "anisotropy": number(1.0, 20.0, 6.0),
        "ring_snap": boolean(False),
        "adopt_existing": boolean(True),
        "overwrite_keyed_drivers": boolean(False),
        # Harmonic solver parameters
        "solver": enum(SOLVER_KINDS, "AUTO"),
        "max_iterations": integer(20, 2000, 400),
        "tolerance": number(1e-8, 1e-2, 1e-6),
        # Corrective-bone parameters
        "presets": array(enum(CORRECTIVE_PRESETS, "FULL_BODY"), 0, 16, []),
        "strength": number(0.0, 2.0, 1.0),
        "custom": nullable(CUSTOM_CORRECTIVE_SCHEMA),
        # Export / Bake / Removal parameters
        "max_influences": integer(1, 8, 4),
        "naming": enum(NAMING_KINDS, "AUTO"),
        "engine": enum(ENGINE_KINDS, "UE5"),
        "frame_start": nullable(integer(-100000, 100000)),
        "frame_end": nullable(integer(-100000, 100000)),
        "frame_step": integer(1, 16, 1),
        "action_name": nullable(text(64)),
        "remove_scope": enum(REMOVE_SCOPES, "ALL"),
        "force_merge_back": boolean(False),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    },
    required=("operation",),
)

TWIST_CORRECTIVE_SCHEMAS = {"twist_corrective_ops": TWIST_CORRECTIVE_SCHEMA}
TWIST_CORRECTIVE_SCENE_KINDS = {"twist_corrective_ops"}
TWIST_CORRECTIVE_MUTATIONS = {
    "twist_corrective_ops": ("scene", "object", "armature", "mesh", "vertex_groups", "constraints", "animation"),
}
TWIST_CORRECTIVE_GEOMETRY_KEEPS = frozenset({"twist_corrective_ops"})
TWIST_CORRECTIVE_NOTES = {
    "twist_corrective_ops": (
        "Game-ready limb twist-bone splitting/adoption (Forearm, UpperArm, Thigh, Shin with gimbal-free C "
        "SWING_TWIST_Y / projected quaternion drivers), anisotropic harmonic edge-loop 'coil-spring' weight "
        "ramping (monotonic 2-node partition of unity, <=4 influences), automated volume-preserving corrective "
        "bones (HIP_GLUTE, HIP_FRONT_CROTCH, SHOULDER_DELTOID, SHOULDER_AXILLA, ELBOW, KNEE, WRIST, FULL_BODY, "
        "CUSTOM) driven purely by C simple expressions (zero Python runtime), LBS deformation validation, "
        "Action baking, and exact reversible removal (INSPECT, DIAGNOSE, PLAN, BUILD_TWIST, ADOPT_TWIST, "
        "SMOOTH_RAMP, BUILD_CORRECTIVES, VALIDATE_DEFORM, BAKE, REMOVE)."
    ),
}

__all__ = (
    "CORRECTIVE_PRESETS",
    "CUSTOM_CORRECTIVE_SCHEMA",
    "ENGINE_KINDS",
    "LIMB_KINDS",
    "NAMING_KINDS",
    "RAMP_MODES",
    "RECEIPT_MODES",
    "REMOVE_SCOPES",
    "SIDE_KINDS",
    "SOLVER_KINDS",
    "TWIST_BASIS_KINDS",
    "TWIST_CORRECTIVE_GEOMETRY_KEEPS",
    "TWIST_CORRECTIVE_MUTATIONS",
    "TWIST_CORRECTIVE_NOTES",
    "TWIST_CORRECTIVE_OPS",
    "TWIST_CORRECTIVE_SCENE_KINDS",
    "TWIST_CORRECTIVE_SCHEMA",
    "TWIST_CORRECTIVE_SCHEMAS",
    "TWIST_MODES",
)
