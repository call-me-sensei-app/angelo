# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed contract for Angelo v3.3.0 Live Eye Motion, Gaze & Auto-Blink Studio (NO_NUMPY_OK)."""

from .action_schema_types import (
    NULLABLE_POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
)

EYE_MOTION_OPS = ("FULL_EYE_LIVE", "GAZE_TRACK", "AUTO_BLINK", "CLEAR_EYE_MOTION")
EYE_WRITE_MODES = ("KEYFRAMES", "CONSTRAINTS")

FACE_EYE_MOTION_SCHEMA = obj({
    "operation": enum(EYE_MOTION_OPS, "FULL_EYE_LIVE"),
    "armature": NULLABLE_POINTER,
    "target_object": NULLABLE_POINTER,
    "target_world": nullable(array(number(-1e4, 1e4), 3, 3)),
    "use_active_camera": boolean(False),
    "frame_start": nullable(integer(-100000, 100000)),
    "frame_end": nullable(integer(-100000, 100000)),
    "max_yaw_deg": number(5.0, 50.0, 32.0),
    "max_pitch_up_deg": number(5.0, 40.0, 22.0),
    "max_pitch_down_deg": number(5.0, 45.0, 28.0),
    "eyelid_follow": number(0.0, 1.0, 0.70),
    "blink_rate_per_min": number(0.0, 45.0, 15.0),
    "double_blink_prob": number(0.0, 0.6, 0.14),
    "gaze_blink_coupling": boolean(True),
    "saccade_amplitude_deg": number(0.0, 6.0, 1.4),
    "saccade_interval_sec": number(0.25, 8.0, 1.35),
    "compose_existing_blink": boolean(True),
    "write_mode": enum(EYE_WRITE_MODES, "KEYFRAMES"),
    "seed": integer(0, 100000, 37),
}, required=("operation",))

FACE_EYE_SCHEMAS = {"face_eye_motion": FACE_EYE_MOTION_SCHEMA}
FACE_EYE_SCENE_KINDS = frozenset()
FACE_EYE_CREATE_KINDS = frozenset()
FACE_EYE_GEOMETRY_KEEPS = frozenset({"face_eye_motion"})
FACE_EYE_MUTATIONS = {"face_eye_motion": ("object", "mesh", "armature", "animation")}
FACE_EYE_NOTES = {
    "face_eye_motion": (
        "Live world-target per-eye gaze tracking with vergence, smooth elliptical limits, non-doubled "
        "eyelid follow, micro-saccades, and probabilistic auto-blink preserving existing face capture."
    ),
}


def face_eye_spec_rules():
    def _check_eye(result, _raw=None):
        p = result["parameters"]
        fs, fe = p.get("frame_start"), p.get("frame_end")
        if fs is not None and fe is not None and int(fe) < int(fs):
            raise ValueError("face_eye_motion requires frame_end >= frame_start")
        if p["write_mode"] == "CONSTRAINTS" and p["operation"] == "AUTO_BLINK":
            raise ValueError("face_eye_motion AUTO_BLINK requires write_mode='KEYFRAMES'")
        return result

    return {"face_eye_motion": _check_eye}


def face_eye_references(operation):
    p = operation.get("parameters") or {}
    return [p[k] for k in ("armature", "target_object") if isinstance(p.get(k), str) and p[k]]
