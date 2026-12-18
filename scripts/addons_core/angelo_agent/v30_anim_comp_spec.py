# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for v3.0.0 Dynamic Flesh Inertia, Clip Time Editor, Heavy-Scene Perf & Deep EXR Exchange (NO_NUMPY_OK)."""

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

HEAVY_PROXY_PROP = "angelo_heavy_proxy_v1"
INC_UNDO_PROP = "angelo_inc_undo_v1"

TISSUE_PRESETS = {
    "ADIPOSE_SOFT": {"mass": 0.92, "stiffness": 42.0, "damping": 5.5, "slide_limit_m": 0.025},
    "MUSCLE_FIRM": {"mass": 1.06, "stiffness": 115.0, "damping": 11.0, "slide_limit_m": 0.014},
    "CHEEK_JIGGLE": {"mass": 0.98, "stiffness": 65.0, "damping": 7.5, "slide_limit_m": 0.018},
    "CUSTOM": {"mass": 1.00, "stiffness": 80.0, "damping": 9.0, "slide_limit_m": 0.020},
}

FLESH_DYNAMIC_SCHEMA = obj({
    "armature": nullable(text(64)),
    "collider_objects": array(text(64), 0, 8, []),
    "tissue_preset": enum(tuple(TISSUE_PRESETS.keys()), "MUSCLE_FIRM"),
    "frames": integer(2, 240, 12),
    "substeps": integer(1, 8, 2),
    "inertia_scale": number(0.0, 5.0, 1.0),
    "slide_strength": number(0.0, 1.0, 0.55),
    "vertex_group": nullable(text(48)),
    "bake_shape_key": boolean(True),
}, required=("tissue_preset",))

TIME_EDITOR_SCHEMA = obj({
    "operation": enum(("STITCH_ROOT_MOTION", "TIME_WARP", "CROSSFADE", "BAKE_TIMELINE", "LAYER_CLIPS"), "STITCH_ROOT_MOTION"),
    "armature": text(64),
    "clip_a_action": text(64),
    "clip_b_action": nullable(text(64)),
    "face_action": nullable(text(64)),
    "face_mesh": nullable(text(64)),
    "face_frame_offset": integer(-100000, 100000, 0),
    "face_speed_scale": number(0.1, 4.0, 1.0),
    "camera_action": nullable(text(64)),
    "camera_object": nullable(text(64)),
    "camera_frame_offset": integer(-100000, 100000, 0),
    "camera_speed_scale": number(0.1, 4.0, 1.0),
    "root_bone": text(64, "Root"),
    "blend_frames": integer(0, 60, 6),
    "speed_scale": number(0.1, 4.0, 1.0),
    "output_action": text(64, "Angelo_StitchedAction"),
}, required=("operation", "armature", "clip_a_action"))

HEAVY_PERF_SCHEMA = obj({
    "operation": enum((
        "PROXY_OPTIMIZE", "RESTORE_FULL", "INCREMENTAL_UNDO_SAVE", "INCREMENTAL_UNDO_REVERT",
        "ISOLATE_EDIT_PATCH", "COMMIT_EDIT_PATCH",
    ), "PROXY_OPTIMIZE"),
    "poly_threshold": integer(4, 5000000, 1000),
    "active_object": nullable(text(64)),
    "target_object": nullable(text(64)),
    "patch_center": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "patch_radius": number(0.01, 500.0, 1.0),
}, required=("operation",))

DEEP_EXR_SCHEMA = obj({
    "operation": enum(("EXPORT_DEEP_AND_COMP", "EXPORT_COMP_ONLY"), "EXPORT_DEEP_AND_COMP"),
    "output_dir": text(512),
    "frame_start": nullable(integer(-1000, 100000)),
    "frame_end": nullable(integer(-1000, 100000)),
    "width": integer(32, 4096, 128),
    "height": integer(32, 4096, 72),
    "depth_slices": integer(2, 16, 4),
    "include_null_objects": array(text(64), 0, 32, []),
}, required=("operation", "output_dir"))

V30_ANIM_COMP_SCHEMAS = {
    "flesh_dynamic_sim": FLESH_DYNAMIC_SCHEMA,
    "time_editor_clips": TIME_EDITOR_SCHEMA,
    "heavy_scene_perf": HEAVY_PERF_SCHEMA,
    "deep_exr_exchange": DEEP_EXR_SCHEMA,
}
V30_ANIM_COMP_SCENE_KINDS = frozenset({"time_editor_clips", "heavy_scene_perf", "deep_exr_exchange"})
V30_ANIM_COMP_MUTATIONS = {
    "flesh_dynamic_sim": ("object", "mesh"),
    "time_editor_clips": ("object",),
    "heavy_scene_perf": ("object", "mesh"),
    "deep_exr_exchange": ("object",),
}
V30_ANIM_COMP_GEOMETRY_KEEPS = frozenset(V30_ANIM_COMP_SCHEMAS.keys())
V30_ANIM_COMP_NOTES = {
    "flesh_dynamic_sim": "flesh_dynamic_sim: second-order viscoelastic soft-tissue inertia & tangential sliding dynamics over bone/collider capsules.",
    "time_editor_clips": "time_editor_clips: non-linear clip Time Editor with root-motion position/yaw alignment, crossfades, time-warp baking, and parallel body/face/camera Slotted-Action clip layering.",
    "heavy_scene_perf": "heavy_scene_perf: heavy-scene viewport bounds-proxy optimizer & sparse vertex-delta incremental undo checkpoints.",
    "deep_exr_exchange": "deep_exr_exchange: multi-depth Deep EXR sample stacks plus open camera, 3D locator (.chan/JSON) & multi-pass compositor exchange.",
}


def v30_anim_comp_spec_rules():
    def _canon_te(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"STITCH_ROOT_MOTION", "CROSSFADE"} and not p.get("clip_b_action"):
            raise ValueError(f"time_editor_clips {p['operation']} requires clip_b_action")
        if p["operation"] == "LAYER_CLIPS" and not (p.get("face_action") or p.get("camera_action")):
            raise ValueError("time_editor_clips LAYER_CLIPS requires face_action or camera_action")
    def _canon_hp(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"INCREMENTAL_UNDO_SAVE", "INCREMENTAL_UNDO_REVERT", "ISOLATE_EDIT_PATCH", "COMMIT_EDIT_PATCH"} and not p.get("target_object"):
            raise ValueError(f"heavy_scene_perf {p['operation']} requires target_object")
    return {"time_editor_clips": _canon_te, "heavy_scene_perf": _canon_hp}


def v30_anim_comp_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    refs = []
    if kind == "flesh_dynamic_sim":
        if isinstance(p.get("armature"), str) and p["armature"].strip():
            refs.append(p["armature"])
        refs.extend(h for h in p.get("collider_objects", ()) if isinstance(h, str) and h.strip())
    elif kind == "time_editor_clips":
        for k in ("armature", "face_mesh", "camera_object"):
            if isinstance(p.get(k), str) and p[k].strip():
                refs.append(p[k])
    elif kind == "heavy_scene_perf":
        for k in ("active_object", "target_object"):
            if isinstance(p.get(k), str) and p[k].strip():
                refs.append(p[k])
    elif kind == "deep_exr_exchange":
        refs.extend(h for h in p.get("include_null_objects", ()) if isinstance(h, str) and h.strip())
    return refs
