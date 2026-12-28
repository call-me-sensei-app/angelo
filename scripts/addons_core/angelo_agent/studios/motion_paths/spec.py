# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Editable 3D Viewport Motion Paths (NO_NUMPY_OK)."""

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

MOTION_PATH_OPS = ("SAMPLE_PATH", "SET_DISPLAY", "EDIT_KEY", "SMOOTH_ARC", "RETIME", "EVEN_SPACING")
RETIME_CURVES = ("LINEAR", "EASE_IN", "EASE_OUT", "EASE_IN_OUT", "REVERSE")

MOTION_PATH_SCHEMA = obj({
    "operation": enum(MOTION_PATH_OPS, "SAMPLE_PATH"),
    "target": nullable(text(64)),
    "bone": nullable(text(64)),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "frame": nullable(integer(-10000, 100000)),
    "world_position": nullable(array(number(-1e5, 1e5), 3, 3)),
    "handle_left_world": nullable(array(number(-1e5, 1e5), 3, 3)),
    "handle_right_world": nullable(array(number(-1e5, 1e5), 3, 3)),
    "strength": number(0.05, 1.0, 0.5),
    "iterations": integer(1, 16, 3),
    "pin_endpoints": boolean(True),
    "retime_curve": enum(RETIME_CURVES, "EASE_IN_OUT"),
    "new_frame_start": nullable(integer(-10000, 100000)),
    "new_frame_end": nullable(integer(-10000, 100000)),
    "show_overlay": boolean(True),
    "show_frame_numbers": boolean(True),
    "show_handles": boolean(True),
    "space": enum(("WORLD", "CAMERA"), "WORLD"),
}, required=("operation",))

MOTION_PATH_SCHEMAS = {"motion_path_ops": MOTION_PATH_SCHEMA}
MOTION_PATH_SCENE_KINDS = {"motion_path_ops"}
MOTION_PATH_MUTATIONS = {"motion_path_ops": ("scene", "object", "animation")}
MOTION_PATH_READ_ONLY_OPS = frozenset({"SAMPLE_PATH"})
MOTION_PATH_GEOMETRY_KEEPS = set()
MOTION_PATH_NOTES = {
    "motion_path_ops": (
        "motion_path_ops: Editable 3D Viewport Motion Paths via Blender 5.3 ChannelBags — sample 3D arc & speeds, "
        "toggle viewport overlay beads/handles, sculpt 3D keyframe positions and time-normalized Bezier handles, "
        "smooth spatial arcs, retime curves, and equalize constant arc-length spacing."
    ),
}
