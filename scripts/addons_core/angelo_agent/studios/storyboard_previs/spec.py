# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``storyboard_previs_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

STORYBOARD_PREVIS_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "SHOT",
    "BIND_CAMERAS",
    "ASSEMBLE_TIMELINE",
    "CONFIG_BURN_IN",
    "PLAYBLAST",
    "ATTACH_STROKES",
)
SHOT_ACTIONS = ("ADD", "EDIT", "REORDER", "REMOVE")
RECEIPT_MODES = ("SUMMARY", "FULL")

STORYBOARD_PREVIS_SCHEMA = obj(
    {
        "operation": enum(STORYBOARD_PREVIS_OPS, "INSPECT"),
        "shot_action": enum(SHOT_ACTIONS, "ADD"),
        "shot_id": nullable(text(48)),
        "title": nullable(text(96)),
        "duration_frames": nullable(integer(1, 100000)),
        "camera_name": nullable(text(64)),
        "lens_mm": nullable(number(8.0, 600.0)),
        "notes": nullable(text(256)),
        "new_index": nullable(integer(0, 1024)),
        "create_missing_cameras": boolean(True),
        "fps": nullable(integer(1, 240)),
        "fps_base": nullable(number(0.5, 2.0)),
        "burn_in_enabled": boolean(True),
        "burn_in_project": text(64, "Angelo Previs"),
        "burn_in_note": nullable(text(128)),
        "show_timecode": boolean(True),
        "show_lens": boolean(True),
        "show_camera": boolean(True),
        "output_path": nullable(text(512)),
        "render_animation": boolean(False),
        "gp_object": nullable(text(64)),
        "armature": nullable(text(64)),
        "bone_name": nullable(text(64)),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

STORYBOARD_PREVIS_SCHEMAS = {"storyboard_previs_ops": STORYBOARD_PREVIS_SCHEMA}
STORYBOARD_PREVIS_SCENE_KINDS = {"storyboard_previs_ops"}
STORYBOARD_PREVIS_MUTATIONS = {
    "storyboard_previs_ops": ("scene", "object", "camera", "sequencer", "animation"),
}
STORYBOARD_PREVIS_GEOMETRY_KEEPS = frozenset()
STORYBOARD_PREVIS_NOTES = {
    "storyboard_previs_ops": (
        "Use for 2D/3D storyboard beat-boards, shot lists with exact rational FPS & drop-frame/NDF SMPTE timecode, "
        "single-source-of-truth multi-camera timeline marker binding and Blender 5.x VSE strip assembly, "
        "client review burn-in playblasts (shot ID, TC, lens, camera, watermark), and Grease Pencil v3 bone attachment · "
        "Not for background render queuing -> render_queue_ops or takes -> scene_take_manage."
    ),
}

__all__ = (
    "SHOT_ACTIONS",
    "STORYBOARD_PREVIS_GEOMETRY_KEEPS",
    "STORYBOARD_PREVIS_MUTATIONS",
    "STORYBOARD_PREVIS_NOTES",
    "STORYBOARD_PREVIS_OPS",
    "STORYBOARD_PREVIS_SCENE_KINDS",
    "STORYBOARD_PREVIS_SCHEMA",
    "STORYBOARD_PREVIS_SCHEMAS",
)
