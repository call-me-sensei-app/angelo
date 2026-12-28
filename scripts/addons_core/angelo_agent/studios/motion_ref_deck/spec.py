# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``motion_ref_deck_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

DECK_OPERATIONS = (
    "INSPECT",
    "BOARD_EDIT",
    "CLIP_ADD",
    "CLIP_SET",
    "CLIP_REMOVE",
    "PLAYBACK_SET",
    "ANNOTATE",
    "CONTACT_SHEET",
    "EXPORT_FRAMES",
)
GRID_MODES = ("1X1", "2X1", "2X2", "3X3")
SYNC_MODES = ("TIMELINE", "INDEPENDENT")
TIMING_MODES = ("REAL_TIME", "FRAME_FOR_FRAME")
LOOP_MODES = ("LOOP", "PINGPONG", "ONCE")
BOARD_ACTIONS = ("CREATE", "RENAME", "SELECT", "DELETE", "SET_LAYOUT")
ANNOT_ACTIONS = ("ADD", "REMOVE", "CLEAR_FRAME", "CLEAR_CLIP")
ANNOT_TOOLS = ("FREEHAND", "LINE", "ARROW", "ARC", "TRAJECTORY")
OVERLAY_ACTIONS = ("KEEP", "OPEN", "CLOSE", "TOGGLE")

MOTION_REF_DECK_SCHEMA = obj({
    "operation": enum(DECK_OPERATIONS, "INSPECT"),
    "board_action": enum(BOARD_ACTIONS, "SELECT"),
    "board_id": nullable(text(48)),
    "board_name": nullable(text(64)),
    "grid_mode": enum(GRID_MODES, "2X2"),
    "tag_filter": nullable(text(48)),
    "clip_id": nullable(text(48)),
    "filepath": nullable(text(512)),
    "label": nullable(text(64)),
    "tags": array(text(32), 0, 16, []),
    "in_frame": nullable(integer(0, 1000000)),
    "out_frame": nullable(integer(0, 1000000)),
    "sync_frame": integer(-100000, 1000000, 1),
    "speed": number(0.05, 4.0, 1.0),
    "sync_mode": enum(SYNC_MODES, "TIMELINE"),
    "timing_mode": enum(TIMING_MODES, "REAL_TIME"),
    "loop_mode": enum(LOOP_MODES, "LOOP"),
    "flip_h": boolean(False),
    "flip_v": boolean(False),
    "zoom": number(0.25, 8.0, 1.0),
    "pan_xy": array(number(-4.0, 4.0), 2, 2, [0.0, 0.0]),
    "opacity": number(0.1, 1.0, 0.92),
    "playing": nullable(boolean(True)),
    "overlay_action": enum(OVERLAY_ACTIONS, "KEEP"),
    "annot_action": enum(ANNOT_ACTIONS, "ADD"),
    "annot_id": nullable(text(48)),
    "tool": enum(ANNOT_TOOLS, "FREEHAND"),
    "frame": nullable(integer(0, 1000000)),
    "hold_frames": integer(1, 500, 1),
    "onion_before": integer(0, 12, 2),
    "onion_after": integer(0, 12, 2),
    "color_rgba": array(number(0.0, 1.0), 4, 4, [1.0, 0.85, 0.15, 1.0]),
    "stroke_width": number(1.0, 16.0, 2.5),
    "points": array(array(number(0.0, 1.0), 2, 2), 0, 256, []),
    "frames": array(integer(0, 1000000), 0, 36, []),
    "columns": integer(1, 6, 4),
    "tile_size": integer(64, 512, 256),
    "image_name": nullable(text(64)),
    "output_path": nullable(text(512)),
    "include_annotations": boolean(True),
}, ["operation"])

MOTION_REF_DECK_SCHEMAS = {"motion_ref_deck_ops": MOTION_REF_DECK_SCHEMA}
MOTION_REF_DECK_SCENE_KINDS = {"motion_ref_deck_ops"}
MOTION_REF_DECK_MUTATIONS = {"motion_ref_deck_ops": ("scene",)}
MOTION_REF_DECK_GEOMETRY_KEEPS = set()
MOTION_REF_DECK_NOTES = {
    "motion_ref_deck_ops": (
        "motion_ref_deck_ops: Cross-platform Motion Video Reference Deck (macOS/Windows/Linux, MoveSpirit-grade). "
        "Organize multi-clip video/image boards (1X1/2X1/2X2/3X3 grids, tags, tabs), timeline-sync or loop clips "
        "(REAL_TIME/FRAME_FOR_FRAME, speed, in/out, H/V flip, zoom/pan), draw frame-bound/onion-skinned annotations "
        "(FREEHAND/LINE/ARROW/ARC/TRAJECTORY), open passive 2D GPU viewport deck, render CONTACT_SHEET into an "
        "in-memory Image readable via angelo_view(image='IMAGE:<name>'), or EXPORT_FRAMES."
    ),
}
