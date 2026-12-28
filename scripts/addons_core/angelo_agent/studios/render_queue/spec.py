# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Non-Blocking Background Render Queue (NO_NUMPY_OK)."""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    obj,
    text,
)

RENDER_QUEUE_OPS = (
    "STATUS",
    "PREFLIGHT",
    "ENQUEUE",
    "START",
    "PAUSE",
    "RESUME",
    "CANCEL",
    "REORDER",
    "CLEAR_DONE",
    "REVIEW_SHEET",
)

RENDER_ENGINE_OVERRIDES = ("KEEP", "CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH", "ANGELO_UNREAL")
RENDER_FORMAT_OVERRIDES = ("KEEP", "PNG", "OPEN_EXR")

QUEUE_JOB_OVERRIDES_SCHEMA = obj({
    "engine": enum(RENDER_ENGINE_OVERRIDES, "KEEP"),
    "output_format": enum(RENDER_FORMAT_OVERRIDES, "KEEP"),
    "samples": nullable(integer(1, 16384)),
    "resolution_x": nullable(integer(64, 16384)),
    "resolution_y": nullable(integer(64, 16384)),
    "keep_viewport_smooth": boolean(True),
})

QUEUE_JOB_INPUT_SCHEMA = obj({
    "label": nullable(text(96)),
    "blend_path": nullable(text(512)),
    "scene_name": nullable(text(64)),
    "camera_name": nullable(text(64)),
    "take_name": nullable(text(64)),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "frame_step": integer(1, 1000, 1),
    "output_dir": nullable(text(512)),
    "overrides": nullable(QUEUE_JOB_OVERRIDES_SCHEMA),
})

RENDER_QUEUE_SCHEMA = obj({
    "operation": enum(RENDER_QUEUE_OPS, "STATUS"),
    "queue_dir": nullable(text(512)),
    "output_dir": nullable(text(512)),
    "jobs": array(QUEUE_JOB_INPUT_SCHEMA, 0, 32, []),
    "job_id": nullable(text(64)),
    "job_ids": array(text(64), 0, 64, []),
    "keep_viewport_smooth": boolean(True),
    "generate_review_sheet": boolean(False),
    "allow_dirty_images": boolean(False),
}, required=("operation",))

RENDER_QUEUE_SCHEMAS = {"render_queue_ops": RENDER_QUEUE_SCHEMA}
RENDER_QUEUE_SCENE_KINDS = {"render_queue_ops"}
RENDER_QUEUE_MUTATIONS = {"render_queue_ops": ("scene",)}
RENDER_QUEUE_READ_ONLY_OPS = frozenset({"STATUS", "PREFLIGHT"})
RENDER_QUEUE_GEOMETRY_KEEPS = set()
RENDER_QUEUE_NOTES = {
    "render_queue_ops": (
        "render_queue_ops: non-blocking background Angelo -b render queue integrated with Takes & Overrides — "
        "queue multiple .blend files, scenes, cameras, or Takes with per-job engine/sample/resolution overrides, "
        "Keep-Viewport-Smooth CPU throttling, pause/resume/cancel/reorder, live progress/ETA, and Director A/B HTML review sheet."
    ),
}
