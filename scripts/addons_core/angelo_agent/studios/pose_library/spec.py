# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Visual Pose & Clip Library, 84-Pose Starter Bank & CoM/Overlap (NO_NUMPY_OK)."""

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
from .pose_bank_data import POSE_BANK_CATEGORIES

POSE_LIB_OPS = (
    "SAVE_POSE",
    "SAVE_CLIP",
    "APPLY_BLEND",
    "LIST",
    "DELETE",
    "COM_HUD",
    "SECONDARY_OVERLAP",
    "SEARCH_BANK",
    "APPLY_BANK",
    "INSPECT_POSE",
    "SET_LIMITS",
)

POSE_SCOPE_MODES = ("FULL", "UPPER", "LOWER")

POSE_LIB_SCHEMA = obj({
    "operation": enum(POSE_LIB_OPS, "LIST"),
    "armature": nullable(text(64)),
    "partner_armature": nullable(text(64)),
    "entry_name": nullable(text(64)),
    "pose_id": nullable(text(64)),
    "category": nullable(enum(("ALL", *POSE_BANK_CATEGORIES))),
    "query": nullable(text(128)),
    "duo_only": boolean(False),
    "random_seed": nullable(integer(0, 2147483647)),
    "limit": integer(1, 100, 25),
    "library_dir": nullable(text(512)),
    "blend_factor": number(0.0, 1.0, 1.0),
    "mirror": boolean(False),
    "pose_scope": enum(POSE_SCOPE_MODES, "FULL"),
    "apply_hands": boolean(True),
    "lock_ground": boolean(True),
    "ground_z": number(-1000.0, 1000.0, 0.0),
    "position_partner": boolean(True),
    "enforce_limits": boolean(True),
    "avoid_collisions": boolean(True),
    "install_constraints": boolean(True),
    "enable_limits": boolean(True),
    "keyframe": boolean(False),
    "selected_only": boolean(False),
    "bone_filter": array(text(64), 0, 128, []),
    "tags": array(text(32), 0, 16, []),
    "frame_start": integer(1, 100000, 1),
    "frame_end": integer(1, 100000, 24),
    "stiffness": number(0.05, 1.0, 0.35),
    "damping": number(0.05, 1.0, 0.55),
    "lag_frames": number(0.25, 12.0, 2.0),
    "create_overlay_objects": boolean(True),
}, required=("operation",))

POSE_LIB_SCHEMAS = {"pose_library_ops": POSE_LIB_SCHEMA}
POSE_LIB_SCENE_KINDS = {"pose_library_ops"}
POSE_LIB_MUTATIONS = {"pose_library_ops": ("scene", "object", "armature")}
POSE_LIB_NOTES = {
    "pose_library_ops": (
        "pose_library_ops: searches & applies Angelo's built-in 84-pose 3D Starter Pose Bank "
        "(SEARCH_BANK / APPLY_BANK: 72 single + 12 two-character duo poses with runtime mesh-calibrated "
        "collision push-out, AAOS ROM clamping, live LIMIT_ROTATION constraints & cross-rig A/T-pose alignment), "
        "audits pose quality (INSPECT_POSE: ROM, mesh/Duo collisions, CoM balance, ground gap), toggles live "
        "anatomical joint limits & collision repair (SET_LIMITS), saves/lists/deletes user poses & clips with "
        "0-100% SLERP blend & L/R mirror, and runs CoM HUD / overlap."
    ),
}
POSE_LIB_GEOMETRY_KEEPS = set()
