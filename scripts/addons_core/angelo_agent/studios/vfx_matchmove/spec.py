# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``vfx_matchmove_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

VFX_MATCHMOVE_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "DETECT_TRACK",
    "CLEAN_TRACKS",
    "SOLVE",
    "ORIENT",
    "PLANAR_TRACK",
    "ATTACH",
    "BUILD_COMP_RIG",
)
SOLVE_MODES = ("AUTO", "FREE", "TRIPOD", "OBJECT")
RECEIPT_MODES = ("SUMMARY", "FULL")

_TRACK_OBS_SCHEMA = obj(
    {
        "track_id": text(48),
        "frame": integer(-100000, 100000, 1),
        "u": number(-2.0, 3.0, 0.5),
        "v": number(-2.0, 3.0, 0.5),
    },
    ["track_id", "frame", "u", "v"],
)

_PLANAR_CORNER_SCHEMA = obj(
    {
        "frame": integer(-100000, 100000, 1),
        "corners": array(array(number(-2.0, 3.0), 2, 2), 4, 4),
    },
    ["frame", "corners"],
)

VFX_MATCHMOVE_SCHEMA = obj(
    {
        "operation": enum(VFX_MATCHMOVE_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "camera_name": nullable(text(64)),
        "clip_name": nullable(text(64)),
        "footage_path": nullable(text(512)),
        "mode": enum(SOLVE_MODES, "AUTO"),
        "width_px": integer(64, 16384, 1920),
        "height_px": integer(64, 16384, 1080),
        "pixel_aspect": number(0.25, 4.0, 1.0),
        "sensor_width_mm": number(1.0, 100.0, 36.0),
        "focal_mm": nullable(number(4.0, 600.0)),
        "k1": number(-1.0, 1.0, 0.0),
        "k2": number(-1.0, 1.0, 0.0),
        "tracks": array(_TRACK_OBS_SCHEMA, 0, 20000, []),
        "planar_frames": array(_PLANAR_CORNER_SCHEMA, 0, 2000, []),
        "plane_width_m": number(0.01, 1000.0, 1.0),
        "plane_height_m": number(0.01, 1000.0, 0.5625),
        "max_reproj_px": number(0.1, 25.0, 1.5),
        "scale_distance_m": nullable(number(0.01, 10000.0)),
        "origin_track_id": nullable(text(48)),
        "scale_track_id": nullable(text(48)),
        "shadow_catcher": boolean(True),
        "light_wrap": number(0.0, 1.0, 0.15),
        "grain_strength": number(0.0, 1.0, 0.08),
        "overscan_margin": number(1.0, 1.5, 1.0),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

VFX_MATCHMOVE_SCHEMAS = {"vfx_matchmove_ops": VFX_MATCHMOVE_SCHEMA}
VFX_MATCHMOVE_SCENE_KINDS = {"vfx_matchmove_ops"}
VFX_MATCHMOVE_MUTATIONS = {
    "vfx_matchmove_ops": ("scene", "object", "camera", "animation", "compositor"),
}
VFX_MATCHMOVE_GEOMETRY_KEEPS = frozenset()
VFX_MATCHMOVE_NOTES = {
    "vfx_matchmove_ops": (
        "Use for video camera tracking/matchmoving, GRIC free-vs-tripod solving, sliding-track quarantine, "
        "lens distortion calibration with overscan, planar/object tracking, metric ground orientation, and "
        "1-click CGI-to-plate compositing (shadow catcher, light-wrap, grain, undistort/redistort) · "
        "Not for live phone AR/gyro streaming -> mocap_studio_ops(VCAM) or single still-photo perspective -> camera_studio_ops."
    ),
}

__all__ = (
    "RECEIPT_MODES",
    "SOLVE_MODES",
    "VFX_MATCHMOVE_GEOMETRY_KEEPS",
    "VFX_MATCHMOVE_MUTATIONS",
    "VFX_MATCHMOVE_NOTES",
    "VFX_MATCHMOVE_OPS",
    "VFX_MATCHMOVE_SCENE_KINDS",
    "VFX_MATCHMOVE_SCHEMA",
    "VFX_MATCHMOVE_SCHEMAS",
)
