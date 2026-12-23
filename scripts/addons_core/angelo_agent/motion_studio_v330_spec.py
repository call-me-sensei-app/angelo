# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Motion Studio scene-program schemas & rules (NO_NUMPY_OK, pure Python).

Exposes typed transactional verbs for:
- ``motion_prompt_timeline``: incremental prompt strips with SHA-256 caching, continuous 0.5-10 s resize,
  reordering, removal, cache attachment (``MARK_GENERATED``), read-only ``PLAN_INCREMENTAL``, and NLA sync;
- ``motion_preview_mannequin``: zero-rig SOMA Preview Mannequin creation and audition-to-character apply;
- ``motion_backend_inspect``: read-only local motion engine capability report (CUDA vs GGML Metal/Vulkan/CPU).
"""

from .action_schema_types import ALIAS, NULLABLE_POINTER, boolean, enum, integer, nullable, number, obj, text

_OPT_BOOL = nullable({"type": "boolean"})

MOTION_PROMPT_TIMELINE_SCHEMA = obj(
    {
        "operation": enum((
            "ADD", "EDIT", "RESIZE", "REORDER", "REMOVE", "MARK_GENERATED", "PLAN_INCREMENTAL", "SYNC_NLA",
        )),
        "text": text(400),
        "seconds": number(0.5, 10.0),
        "seed": integer(0, 2147483647),
        "global_seed": integer(0, 2147483647),
        "use_global_seed": _OPT_BOOL,
        "include_in_generation": _OPT_BOOL,
        "chain_from_previous": _OPT_BOOL,
        "blend_to_next": _OPT_BOOL,
        "capture_start_pose": boolean(False),
        "capture_end_pose": boolean(False),
        "clear_start_pose": boolean(False),
        "clear_end_pose": boolean(False),
        "action_name": text(128),
        "item_index": integer(0, 10000),
        "dst_index": integer(0, 10000),
        "target_frame": integer(-1048574, 1048574),
        "root_motion": enum(("KEEP", "IN_PLACE", "ROOT")),
    },
    required=("operation",),
)

MOTION_PREVIEW_MANNEQUIN_SCHEMA = obj(
    {
        "operation": enum(("CREATE", "APPLY_TO_RIG")),
        "name": text(63),
        "alias": ALIAS,
        "reuse_existing": boolean(True),
        "source_object": NULLABLE_POINTER,
        "target_object": NULLABLE_POINTER,
        "root_motion": enum(("KEEP", "IN_PLACE", "ROOT"), default="KEEP"),
        "plant_feet": boolean(True),
    },
    required=("operation",),
)

MOTION_BACKEND_INSPECT_SCHEMA = obj(
    {
        "engine": enum(("AUTO", "KIMODO", "KIMODO_GGML", "MOTIONBRICKS"), default="AUTO"),
    },
)

MOTION_STUDIO_V330_SCHEMAS = {
    "motion_prompt_timeline": MOTION_PROMPT_TIMELINE_SCHEMA,
    "motion_preview_mannequin": MOTION_PREVIEW_MANNEQUIN_SCHEMA,
    "motion_backend_inspect": MOTION_BACKEND_INSPECT_SCHEMA,
}

MOTION_STUDIO_V330_CREATE_KINDS = frozenset({"motion_preview_mannequin"})
MOTION_STUDIO_V330_SCENE_KINDS = frozenset({"motion_backend_inspect"})
MOTION_STUDIO_V330_GEOMETRY_KEEPS = frozenset({
    "motion_prompt_timeline", "motion_preview_mannequin", "motion_backend_inspect",
})

MOTION_STUDIO_V330_MUTATIONS = {
    "motion_prompt_timeline": ("object",),
    "motion_preview_mannequin": ("object",),
    "motion_backend_inspect": (),
}

MOTION_STUDIO_V330_NOTES = {
    "motion_prompt_timeline": (
        "Author, edit, resize (0.5-10.0 s), reorder, remove, mark generated, plan incremental caching "
        "(read-only PLAN_INCREMENTAL), or sync NLA strips on a rig's Pose Connector timeline."
    ),
    "motion_preview_mannequin": (
        "Create or reuse Angelo's lightweight SOMA Preview Mannequin for zero-rig prompt auditioning, or "
        "retarget and foot-plant a winning preview action from source_object onto target_object."
    ),
    "motion_backend_inspect": (
        "Read-only report of available local motion engines (Kimodo CUDA, Kimodo GGML Metal/Vulkan/CPU, "
        "MotionBricks CPU), hardware verdicts, install paths, and verified local bundle readiness."
    ),
}


def _validate_motion_prompt_op(result, operation=None):
    _ = operation
    p = (result or {}).get("parameters") or {}
    op = str(p.get("operation", "")).upper()
    if op == "ADD" and not str(p.get("text") or "").strip():
        raise ValueError("motion_prompt_timeline ADD requires non-empty text")
    if op in ("EDIT", "RESIZE", "REORDER", "REMOVE", "MARK_GENERATED") and p.get("item_index") is None:
        raise ValueError("motion_prompt_timeline %s requires item_index" % op)
    if op == "RESIZE" and p.get("seconds") is None:
        raise ValueError("motion_prompt_timeline RESIZE requires seconds (0.5-10.0)")
    if op == "REORDER" and p.get("dst_index") is None:
        raise ValueError("motion_prompt_timeline REORDER requires dst_index")
    if op == "MARK_GENERATED" and not str(p.get("action_name") or "").strip():
        raise ValueError("motion_prompt_timeline MARK_GENERATED requires action_name")


def _validate_preview_op(result, operation=None):
    _ = operation
    p = (result or {}).get("parameters") or {}
    if str(p.get("operation", "")).upper() == "APPLY_TO_RIG" and not p.get("target_object"):
        raise ValueError("motion_preview_mannequin APPLY_TO_RIG requires target_object")


def motion_studio_v330_spec_rules():
    """Return registry semantic validator callables for ``action_v330_registry``."""
    return {
        "motion_prompt_timeline": _validate_motion_prompt_op,
        "motion_preview_mannequin": _validate_preview_op,
    }


def motion_studio_v330_references(operation):
    params = operation.get("parameters") or {}
    refs = []
    if operation.get("kind") == "motion_preview_mannequin":
        for key in ("source_object", "target_object"):
            ref = params.get(key)
            if isinstance(ref, str):
                refs.append(ref)
    return refs


def motion_studio_v330_written_extra(operation):
    params = operation.get("parameters") or {}
    if operation.get("kind") == "motion_preview_mannequin" and params.get("operation") == "APPLY_TO_RIG":
        tgt = params.get("target_object")
        if isinstance(tgt, str):
            return [tgt]
    return []


def motion_studio_v330_work_counts(kind, params, base_counts=None):
    del kind, params, base_counts
    return (0, 0, 0)
