# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Camera Studio: Perspective Match, Relighting, Physical Exposure & Motion Rigs (NO_NUMPY_OK)."""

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

CAMERA_STUDIO_OPS = (
    "INSPECT",
    "MATCH_SOLVE",
    "MATCH_APPLY",
    "RELIGHT_ESTIMATE",
    "RELIGHT_APPLY",
    "SET_EXPOSURE",
    "LEVEL_VERTICALS",
    "RIG_ADD",
    "RIG_BAKE",
    "RIG_REMOVE",
)

CAMERA_RIG_TYPES = ("LAZY_FOLLOW", "HANDHELD", "TARGET_SWITCH", "TURNTABLE")
BOKEH_PRESETS = ("NEUTRAL", "ANAMORPHIC_2X", "SWIRLY_VINTAGE", "CLEAN_CIRCULAR", "HEX_6_BLADE")

VP_LINE_SCHEMA = obj({
    "axis": enum(("X", "Y", "Z"), "X"),
    "p0": array(number(-1e5, 1e5), 2, 2, [0.0, 0.0]),
    "p1": array(number(-1e5, 1e5), 2, 2, [100.0, 100.0]),
    "weight": number(0.05, 10.0, 1.0),
}, required=("axis", "p0", "p1"))

METRIC_REF_SCHEMA = obj({
    "p0": array(number(-1e5, 1e5), 2, 2, [0.0, 0.0]),
    "p1": array(number(-1e5, 1e5), 2, 2, [0.0, 100.0]),
    "length_m": number(0.001, 10000.0, 1.0),
    "axis": enum(("X", "Y", "Z"), "Z"),
}, required=("p0", "p1", "length_m"))

SHADOW_CUE_SCHEMA = obj({
    "base": array(number(-1e5, 1e5), 2, 2, [500.0, 600.0]),
    "top": array(number(-1e5, 1e5), 2, 2, [500.0, 400.0]),
    "tip": array(number(-1e5, 1e5), 2, 2, [650.0, 620.0]),
    "lit_rgb": nullable(array(number(0.0, 10.0), 3, 3)),
    "shadow_rgb": nullable(array(number(0.0, 10.0), 3, 3)),
}, required=("base", "top", "tip"))

CAMERA_STUDIO_SCHEMA = obj({
    "operation": enum(CAMERA_STUDIO_OPS, "INSPECT"),
    "camera_object": nullable(text(64)),
    "camera_name": text(64, "Angelo_Matched_Camera"),
    # Perspective match (#1)
    "image_path": nullable(text(512)),
    "image_width_px": integer(64, 16384, 1920),
    "image_height_px": integer(64, 16384, 1080),
    "sensor_width_mm": number(4.0, 100.0, 36.0),
    "focal_mm": nullable(number(6.0, 600.0)),
    "principal_point_px": nullable(array(number(-1e5, 1e5), 2, 2)),
    "lines": array(VP_LINE_SCHEMA, 0, 64, []),
    "axis_signs": array(integer(-1, 1), 3, 3, [1, 1, 1]),
    "camera_height_m": number(0.05, 500.0, 1.6),
    "reference": nullable(METRIC_REF_SCHEMA),
    "create_floor": boolean(True),
    "floor_size_m": number(0.5, 500.0, 12.0),
    "shadow_catcher": boolean(True),
    "attach_backplate": boolean(True),
    # Relighting (#1)
    "shadow_cue": nullable(SHADOW_CUE_SCHEMA),
    "sun_energy": number(0.1, 100.0, 4.0),
    "fill_strength": number(0.0, 10.0, 0.6),
    "light_name": text(64, "Angelo_Backplate_Sun"),
    # Physical camera (#6)
    "fstop": number(0.7, 64.0, 2.8),
    "shutter_s": number(1.0 / 16000.0, 30.0, 1.0 / 125.0),
    "iso": number(25.0, 102400.0, 100.0),
    "exposure_comp_ev": number(-10.0, 10.0, 0.0),
    "preserve_scene_brightness": boolean(True),
    "kelvin": number(1500.0, 15000.0, 5600.0),
    "white_balance_tint": number(-150.0, 150.0, 0.0),
    "enable_dof": boolean(True),
    "focus_distance_m": nullable(number(0.05, 5000.0)),
    "bokeh_preset": enum(BOKEH_PRESETS, "NEUTRAL"),
    "vignette_strength": number(0.0, 1.0, 0.0),
    "max_pitch_deg": number(5.0, 65.0, 55.0),
    # Motion rigs (#6)
    "rig_type": enum(CAMERA_RIG_TYPES, "LAZY_FOLLOW"),
    "target_object": nullable(text(64)),
    "target_objects": array(text(64), 0, 16, []),
    "switch_frames": array(integer(-10000, 100000), 0, 16, []),
    "frame_start": integer(-10000, 100000, 1),
    "frame_end": integer(-10000, 100000, 120),
    "damping": number(0.05, 0.99, 0.82),
    "stiffness": number(0.5, 60.0, 12.0),
    "shake_amplitude_m": number(0.0, 1.0, 0.025),
    "shake_rot_deg": number(0.0, 15.0, 0.8),
    "shake_frequency_hz": number(0.1, 12.0, 1.8),
    "orbit_radius_m": number(0.2, 500.0, 4.0),
    "orbit_height_m": number(-100.0, 500.0, 1.5),
    "orbit_revolutions": number(-10.0, 10.0, 1.0),
    "seed": integer(0, 100000, 42),
}, required=("operation",))

CAMERA_STUDIO_SCHEMAS = {"camera_studio_ops": CAMERA_STUDIO_SCHEMA}
CAMERA_STUDIO_SCENE_KINDS = {"camera_studio_ops"}
CAMERA_STUDIO_MUTATIONS = {"camera_studio_ops": ("scene", "object", "camera", "light", "world")}
CAMERA_STUDIO_READ_ONLY_OPS = frozenset({"INSPECT", "MATCH_SOLVE", "RELIGHT_ESTIMATE"})
CAMERA_STUDIO_GEOMETRY_KEEPS = set()
CAMERA_STUDIO_NOTES = {
    "camera_studio_ops": (
        "camera_studio_ops: fSpy-grade 1/2/3-point perspective camera matching from vanishing lines + metric scale "
        "and shadow-cue backplate relighting, plus Photographer-grade physical exposure (EV100/ISO/Shutter/f-Stop), "
        "Kelvin white balance, auto 2-point vertical tilt-shift leveling, and procedural camera rigs "
        "(LAZY_FOLLOW, HANDHELD, TARGET_SWITCH, TURNTABLE)."
    ),
}
