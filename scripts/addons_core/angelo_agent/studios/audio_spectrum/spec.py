# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Real Audio-Reactive FFT Spectrum Engine (NO_NUMPY_OK)."""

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

AUDIO_SPECTRUM_OPS = ("INSPECT", "ANALYZE", "BIND_FIELD", "BAKE_FCURVES", "UNBIND")
AUDIO_TARGET_MODES = ("SCALE_Z", "LOCATION_Z", "LIGHT_ENERGY", "CAMERA_SHAKE", "EMISSION_STRENGTH", "CUSTOM_PROP")

AUDIO_TARGET_SCHEMA = obj({
    "object_name": text(64, "Cube"),
    "mode": enum(AUDIO_TARGET_MODES, "SCALE_Z"),
    "band_index": integer(0, 31, 0),
    "use_onset_gate": boolean(False),
    "base_value": number(-1e4, 1e4, 1.0),
    "gain": number(-1e4, 1e4, 2.0),
    "property_name": text(64, "angelo_audio_band"),
}, required=("object_name",))

AUDIO_SPECTRUM_SCHEMA = obj({
    "operation": enum(AUDIO_SPECTRUM_OPS, "INSPECT"),
    "audio_path": nullable(text(512)),
    "target_object": nullable(text(64)),
    "bands": integer(4, 32, 8),
    "band_index": integer(0, 31, 0),
    "freq_min_hz": number(20.0, 2000.0, 20.0),
    "freq_max_hz": number(500.0, 22000.0, 16000.0),
    "attack_ms": number(1.0, 500.0, 15.0),
    "release_ms": number(5.0, 2000.0, 120.0),
    "onset_sensitivity": number(0.5, 5.0, 1.4),
    "min_onset_gap_ms": number(40.0, 1000.0, 120.0),
    "frame_start": integer(-10000, 100000, 1),
    "frame_end": nullable(integer(-10000, 100000)),
    "field_name": text(48, "AudioSpectrum"),
    "targets": array(AUDIO_TARGET_SCHEMA, 0, 32, []),
    "seed": integer(0, 100000, 42),
}, required=("operation",))

AUDIO_SPECTRUM_SCHEMAS = {"audio_spectrum_ops": AUDIO_SPECTRUM_SCHEMA}
AUDIO_SPECTRUM_SCENE_KINDS = {"audio_spectrum_ops"}
AUDIO_SPECTRUM_MUTATIONS = {"audio_spectrum_ops": ("scene", "object", "mesh", "light", "camera", "materials", "animation")}
AUDIO_SPECTRUM_READ_ONLY_OPS = frozenset({"INSPECT", "ANALYZE"})
AUDIO_SPECTRUM_GEOMETRY_KEEPS = set()
AUDIO_SPECTRUM_NOTES = {
    "audio_spectrum_ops": (
        "audio_spectrum_ops: true C4D Sound Effector / Audio-Reactive FFT Spectrum Engine — cross-platform "
        "in-process WAV/MP3/OGG/FLAC decode, dual-window STFT (8192 low / 2048 mid-high, 4-32 bands), "
        "log-spectral-flux onset/beat & BPM detection, exponential attack/release envelopes, binding to "
        "MoGraph AUDIO fields and baking directly to Blender 5.3 ChannelBag F-Curves for objects, shaders, lights & camera shake."
    ),
}
