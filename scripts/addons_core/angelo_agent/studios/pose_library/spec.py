# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Visual Pose & Clip Library + Physics Anim CoM/Overlap (NO_NUMPY_OK)."""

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

POSE_LIB_OPS = (
    "SAVE_POSE",
    "SAVE_CLIP",
    "APPLY_BLEND",
    "LIST",
    "DELETE",
    "COM_HUD",
    "SECONDARY_OVERLAP",
)

POSE_LIB_SCHEMA = obj({
    "operation": enum(POSE_LIB_OPS, "LIST"),
    "armature": nullable(text(64)),
    "entry_name": nullable(text(64)),
    "library_dir": nullable(text(512)),
    "blend_factor": number(0.0, 1.0, 1.0),
    "mirror": boolean(False),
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
        "pose_library_ops: saves/lists/deletes visual poses & multi-frame animation clips, blends them 0-100% "
        "with L/R mirror & cross-rig retargeting, computes live Center-of-Mass (CoM) + foot support polygon "
        "balance HUD, and runs 1-click secondary overlap spring passes."
    ),
}
POSE_LIB_GEOMETRY_KEEPS = set()
