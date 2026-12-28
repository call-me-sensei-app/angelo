# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 Visual Pose & Clip Library + Physics-Assisted CoM HUD & Secondary Overlap."""

from .spec import (
    POSE_LIB_GEOMETRY_KEEPS,
    POSE_LIB_MUTATIONS,
    POSE_LIB_NOTES,
    POSE_LIB_SCENE_KINDS,
    POSE_LIB_SCHEMAS,
)
from .store import PoseClipLibrary, mirror_bone_name, resolve_cross_rig_bone

__all__ = [
    "POSE_LIB_GEOMETRY_KEEPS",
    "POSE_LIB_MUTATIONS",
    "POSE_LIB_NOTES",
    "POSE_LIB_SCENE_KINDS",
    "POSE_LIB_SCHEMAS",
    "PoseClipLibrary",
    "mirror_bone_name",
    "resolve_cross_rig_bone",
]
