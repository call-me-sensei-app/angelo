# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Schema, validation, and presets for Multi-Pass 3D Blockout Reference Video Guides (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

BLOCKOUT_PASSES = ("COLOR", "CLAY", "COLOR_ID", "CEL", "DEPTH", "CAMERA_NORMAL", "EDGE")
BLOCKOUT_CAMERA_MOVES = ("SCENE_CAMERA", "TURNTABLE", "ORBIT", "DOLLY", "CRANE")
BLOCKOUT_ENGINES = ("AUTO", "BLENDER_EEVEE", "CYCLES", "BLENDER_WORKBENCH")
BLOCKOUT_COLOR_ID_MODES = ("OBJECT", "COLLECTION", "MATERIAL")

BLOCKOUT_PRESETS = {
    "VIDEO_GEN_4PASS": ("CLAY", "DEPTH", "CAMERA_NORMAL", "EDGE"),
    "VIDEO_GEN_5PASS": ("CLAY", "COLOR_ID", "DEPTH", "CAMERA_NORMAL", "EDGE"),
    "COLOR_CLAY_CEL": ("COLOR", "CLAY", "CEL"),
    "ANIME_LINE_CONTROL": ("COLOR_ID", "DEPTH", "EDGE"),
    "CLAY_AND_DEPTH": ("CLAY", "DEPTH"),
}

DEFAULT_PASSES = ("CLAY", "COLOR_ID", "DEPTH", "CAMERA_NORMAL", "EDGE")

BLOCKOUT_VIDEO_RENDER_SCHEMA = obj({
    "preset": enum(("CUSTOM", *BLOCKOUT_PRESETS.keys()), "VIDEO_GEN_5PASS"),
    "passes": array(enum(BLOCKOUT_PASSES, "CLAY"), 1, len(BLOCKOUT_PASSES), list(DEFAULT_PASSES)),
    "camera_move": enum(BLOCKOUT_CAMERA_MOVES, "SCENE_CAMERA"),
    "engine": enum(BLOCKOUT_ENGINES, "AUTO"),
    "cycles_device": enum(("SCENE", "CPU", "GPU"), "SCENE"),
    "color_id_mode": enum(BLOCKOUT_COLOR_ID_MODES, "OBJECT"),
    "width": integer(64, 4096, 768),
    "height": integer(64, 4096, 432),
    "fps": integer(1, 120, 24),
    "frame_start": nullable(integer(-100000, 100000)),
    "frame_end": nullable(integer(-100000, 100000)),
    "depth_near": nullable(number(0.001, 10000.0)),
    "depth_far": nullable(number(0.01, 100000.0)),
    "invert_depth": boolean(True),
    "edge_threshold": number(0.01, 2.0, 0.18),
    "edge_invert": boolean(True),
    "angle_deg": number(-720.0, 720.0, 45.0),
    "dolly_distance": number(-50.0, 50.0, 1.2),
    "cycles_samples": integer(1, 256, 8),
    "export_mp4": boolean(True),
    "use_frame_store": boolean(True),
    "burn_frame_counter": boolean(False),
    "output_dir": nullable(text(512)),
    "dry_run": boolean(False),
})

BLOCKOUT_VIDEO_SCHEMAS = {"blockout_video_render": BLOCKOUT_VIDEO_RENDER_SCHEMA}
BLOCKOUT_VIDEO_SCENE_KINDS = frozenset({"blockout_video_render"})
BLOCKOUT_VIDEO_MUTATIONS = {"blockout_video_render": ("scene",)}
BLOCKOUT_VIDEO_NOTES = {
    "blockout_video_render": (
        "blockout_video_render: renders synchronized multi-pass 3D reference video guides "
        "(COLOR beauty, CLAY, COLOR_ID per character/prop, 3-band toon CEL, linear DEPTH, CAMERA_NORMAL, "
        "and crisp EDGE; presets include COLOR_CLAY_CEL) with content-addressed Frame Store reuse "
        "(use_frame_store=True, hardware-accelerated FFmpeg MP4 stitch), optional burn_frame_counter, and manifest.json."
    ),
}


def resolve_passes(preset="VIDEO_GEN_5PASS", passes=None):
    preset_u = str(preset or "CUSTOM").upper()
    if preset_u in BLOCKOUT_PRESETS and passes is None:
        return tuple(BLOCKOUT_PRESETS[preset_u])
    raw = tuple(str(p).upper() for p in (passes or DEFAULT_PASSES))
    dedup = []
    for p in raw:
        if p not in BLOCKOUT_PASSES:
            raise ValueError(f"Unsupported blockout pass: {p!r}")
        if p not in dedup:
            dedup.append(p)
    if not dedup:
        raise ValueError("Select at least one blockout guide pass")
    return tuple(dedup)


def canonical_blockout_video(result, raw=None):
    params = result["parameters"]
    raw_params = (raw or {}).get("parameters") or {}
    preset = str(params.get("preset") or "VIDEO_GEN_5PASS").upper()
    if "passes" not in raw_params and preset in BLOCKOUT_PRESETS:
        params["passes"] = list(BLOCKOUT_PRESETS[preset])
    else:
        params["passes"] = list(resolve_passes(preset, params.get("passes")))
    fs, fe = params.get("frame_start"), params.get("frame_end")
    if fs is not None and fe is not None and int(fe) < int(fs):
        raise ValueError("blockout_video_render frame_end must be >= frame_start")
    near, far = params.get("depth_near"), params.get("depth_far")
    if near is not None and far is not None and float(far) <= float(near):
        raise ValueError("blockout_video_render depth_far must be > depth_near")
    if fs is not None and fe is not None and (int(fe) - int(fs) + 1) > 1200:
        raise ValueError("blockout_video_render frame span exceeds 1200 frames")


def blockout_video_spec_rules():
    return {"blockout_video_render": canonical_blockout_video}


def blockout_video_references(_operation):
    return []


def blockout_video_work_counts(_kind, params, base_counts):
    w = int(params.get("width", 768))
    h = int(params.get("height", 432))
    p_count = max(1, len(params.get("passes") or DEFAULT_PASSES))
    return base_counts[0], base_counts[1], max(base_counts[2], (w * h * p_count) // 4096)


def plan_blockout_manifest(params, scene_start=1, scene_end=24, scene_fps=24):
    """Pure-Python render plan & expected file layout preview (NO_NUMPY_OK)."""
    device = str(params.get("cycles_device") or "SCENE").upper()
    if device not in {"SCENE", "CPU", "GPU"}:
        raise ValueError("cycles_device must be SCENE, CPU or GPU")
    fs = int(scene_start if params.get("frame_start") is None else params["frame_start"])
    fe = int(scene_end if params.get("frame_end") is None else params["frame_end"])
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    passes = list(resolve_passes(params.get("preset", "CUSTOM"), params.get("passes")))
    return {
        "passes": passes,
        "camera_move": str(params.get("camera_move") or "SCENE_CAMERA").upper(),
        "engine": str(params.get("engine") or "AUTO").upper(),
        "cycles_device": device,
        "width": int(params.get("width", 768)),
        "height": int(params.get("height", 432)),
        "fps": int(params.get("fps") or scene_fps),
        "frame_start": fs,
        "frame_end": fe,
        "frame_count": (fe - fs + 1),
        "color_id_mode": str(params.get("color_id_mode") or "OBJECT").upper(),
        "invert_depth": bool(params.get("invert_depth", True)),
        "edge_threshold": float(params.get("edge_threshold", 0.18)),
        "edge_invert": bool(params.get("edge_invert", True)),
        "export_mp4": bool(params.get("export_mp4", True)),
        "use_frame_store": bool(params.get("use_frame_store", True)),
        "burn_frame_counter": bool(params.get("burn_frame_counter", False)),
    }
