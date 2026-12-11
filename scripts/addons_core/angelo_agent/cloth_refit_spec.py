# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed pure-Python specs, pose batteries, budgets, and validators for profile-free avatar clothing refit.

Imports NO ``bpy`` and NO ``numpy`` so bare system ``python3`` release gates and schema registries stay dependency-free.
"""

import re

from . import read_only
from .action_schema_types import (
    NULLABLE_POINTER,
    POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

MAX_GARMENT_VERTS = 150_000
MAX_BODY_VERTS = 250_000
MAX_SIM_SUBSTEPS = 60
MAX_CLIPPING_POSES = 12
MAX_CLIPPING_ITERS = 16
MAX_BONE_INFLUENCES = 8
MAX_WEIGHT_WORK_BYTES = 128 * 1024 * 1024
MAX_BODY_SPARSE_K = 8

DEFAULT_MASK_GROUP = "angelo_covered"
DEFAULT_MASK_MODIFIER = "angelo_hide_covered"
ORIG_COORDS_ATTR = "angelo_refit_orig_co"
ORIG_FP_PROP = "angelo_refit_last_fp"
REFIT_KEY_PROP = "angelo_refit_export_key"

ALIGN_MODES = ("AUTO", "BODY_FRAME", "NONE")
FIT_PRESETS = ("SNUG", "STANDARD", "LOOSE")
FIT_PRESET_CLEARANCE_MM = read_only.frozen({"SNUG": 2.0, "STANDARD": 3.5, "LOOSE": 7.5})
FIT_PRESET_EASE_MM = read_only.frozen({"SNUG": 0.0, "STANDARD": 3.5, "LOOSE": 12.0})
FIT_PRESET_STIFFNESS = read_only.frozen({"SNUG": 0.90, "STANDARD": 0.78, "LOOSE": 0.62})
FIT_PRESET_BEND_STIFFNESS = read_only.frozen({"SNUG": 0.42, "STANDARD": 0.30, "LOOSE": 0.18})

CLIPPING_FIX_MODES = ("REST_PUSH", "CORRECTIVE_KEYS", "BODY_MASK", "HYBRID")
EXPORT_MODES = ("SHAPE_KEY", "ORIGINAL_KEY", "TOGGLE", "BOTH")
POSE_BATTERY_PROFILES = ("STANDARD", "UPPER_BODY", "LOWER_BODY", "FULL")

# Deterministic profile-free anatomical test poses:
# Each entry maps (pose_id, category, primary_role, ((role, axis_code, degrees), ...)).
# Anatomical axis codes are resolved from the avatar's inferred spatial frame (zero conversion profiles):
#   ABDUCT    : swing limb outward/upward away from body midline (mirrored L/R)
#   FLEX_FWD  : swing limb or trunk forward toward avatar front
#   TWIST     : axial twist around avatar up axis
#   BEND_KNEE : flex lower leg backward
#   BEND_ELBOW: flex forearm forward/inward
#   SHRUG     : lift shoulder/clavicle upward
POSE_DEFINITIONS = read_only.frozen({
    "arms_raised": (
        "UPPER",
        "upper_arm_l",
        (
            ("clavicle_l", "SHRUG", 14.0),
            ("clavicle_r", "SHRUG", 14.0),
            ("upper_arm_l", "ABDUCT", 72.0),
            ("upper_arm_r", "ABDUCT", 72.0),
        ),
    ),
    "arms_forward": (
        "UPPER",
        "upper_arm_l",
        (
            ("upper_arm_l", "FLEX_FWD", 62.0),
            ("upper_arm_r", "FLEX_FWD", 62.0),
            ("forearm_l", "BEND_ELBOW", 36.0),
            ("forearm_r", "BEND_ELBOW", 36.0),
        ),
    ),
    "torso_twist_l": (
        "TORSO",
        "chest",
        (
            ("spine", "TWIST", 20.0),
            ("chest", "TWIST", 22.0),
        ),
    ),
    "torso_twist_r": (
        "TORSO",
        "chest",
        (
            ("spine", "TWIST", -20.0),
            ("chest", "TWIST", -22.0),
        ),
    ),
    "crouch_bend": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "FLEX_FWD", 52.0),
            ("thigh_r", "FLEX_FWD", 52.0),
            ("shin_l", "BEND_KNEE", 64.0),
            ("shin_r", "BEND_KNEE", 64.0),
            ("spine", "FLEX_FWD", 16.0),
        ),
    ),
    "shoulder_shrug": (
        "UPPER",
        "clavicle_l",
        (
            ("clavicle_l", "SHRUG", 18.0),
            ("clavicle_r", "SHRUG", 18.0),
            ("upper_arm_l", "ABDUCT", -16.0),
            ("upper_arm_r", "ABDUCT", -16.0),
        ),
    ),
    "stride_step": (
        "LOWER",
        "thigh_l",
        (
            ("thigh_l", "FLEX_FWD", 44.0),
            ("thigh_r", "FLEX_FWD", -26.0),
            ("shin_l", "BEND_KNEE", 28.0),
            ("shin_r", "BEND_KNEE", 36.0),
        ),
    ),
})

POSE_PROFILES = read_only.frozen({
    "STANDARD": ("arms_raised", "arms_forward", "torso_twist_l", "crouch_bend", "shoulder_shrug"),
    "UPPER_BODY": ("arms_raised", "arms_forward", "torso_twist_l", "shoulder_shrug"),
    "LOWER_BODY": ("crouch_bend", "stride_step"),
    "FULL": (
        "arms_raised", "arms_forward", "torso_twist_l", "torso_twist_r",
        "crouch_bend", "shoulder_shrug", "stride_step",
    ),
})

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_]+")


def sanitize_slug(raw, fallback="garment", max_len=42):
    """Turn an arbitrary Blender object name into a clean ASCII identifier slug."""
    cleaned = _SLUG_RE.sub("_", str(raw or "")).strip("_")
    return (cleaned[:max_len] if cleaned else fallback)


def refit_shape_key_name(avatar_name, custom_name=None, *, original_key=False):
    """Canonical non-destructive Shape Key name (<= 63 chars for Blender RNA)."""
    if custom_name and str(custom_name).strip():
        cleaned = str(custom_name).strip()[:63]
        if cleaned == "Basis":
            raise ValueError("shape_key_name cannot be 'Basis'")
        return cleaned
    if original_key:
        return "Original_Fit"
    slug = sanitize_slug(avatar_name, fallback="Avatar", max_len=56)
    return ("Refit_" + slug)[:63]


def corrective_key_name(pose_id):
    """Canonical CORRECTIVE Shape Key name recognized by ``shape_key_classify``."""
    return ("corr_refit_" + sanitize_slug(pose_id, fallback="pose", max_len=50))[:63]


def toggle_property_name(garment_name, custom_name=None):
    """Canonical custom property name on avatar armature/body driving garment toggle."""
    if custom_name and str(custom_name).strip():
        return sanitize_slug(custom_name, fallback="cloth_toggle", max_len=60)
    return ("cloth_" + sanitize_slug(garment_name, fallback="garment", max_len=54))[:60]


def mask_group_name(garment_name=None, custom_name=None):
    """Canonical covered-body vertex group name (per-garment when unspecified)."""
    if custom_name and str(custom_name).strip():
        return str(custom_name).strip()[:63]
    if garment_name and str(garment_name).strip():
        return ("angelo_covered_" + sanitize_slug(garment_name, fallback="garment", max_len=48))[:63]
    return DEFAULT_MASK_GROUP


def mask_modifier_name(custom_name=None, *, garment_name=None):
    """Canonical Mask modifier name for covered-body hiding (per-garment when unspecified)."""
    if custom_name and str(custom_name).strip():
        return str(custom_name).strip()[:63]
    if garment_name and str(garment_name).strip():
        return ("angelo_hide_" + sanitize_slug(garment_name, fallback="garment", max_len=51))[:63]
    return DEFAULT_MASK_MODIFIER


CLOTH_REFIT_AVATAR_SCHEMA = obj({
    "body_object": POINTER,
    "source_body": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    "align_mode": enum(ALIGN_MODES, "AUTO"),
    "match_rest_pose": boolean(True),
    "clearance_mm": number(0.0, 40.0, 3.5),
    "ease_mm": number(-5.0, 40.0, 0.0),
    "hem_offset_mm": number(-150.0, 150.0, 0.0),
    "stiffness": number(0.05, 1.0, 0.82),
    "bend_stiffness": number(0.0, 1.0, 0.35),
    "sim_steps": integer(0, MAX_SIM_SUBSTEPS, 18),
    "pin_groups": dict(array(text(64), 0, 8, []), uniqueItems=True),
    "transfer_weights": boolean(True),
    "weight_smooth_iters": integer(0, 20, 4),
    "preserve_rigid_islands": boolean(True),
    "max_bone_influences": integer(0, MAX_BONE_INFLUENCES, 4),
    "store_as_shape_key": boolean(False),
    "shape_key_name": nullable(text(64)),
}, ["body_object"])

CLOTH_REFIT_CLIPPING_FIX_SCHEMA = obj({
    "body_object": POINTER,
    "armature": NULLABLE_POINTER,
    "pose_profile": enum(POSE_BATTERY_PROFILES, "STANDARD"),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "frame_step": integer(1, 60, 5),
    "fix_mode": enum(CLIPPING_FIX_MODES, "HYBRID"),
    "clearance_mm": number(0.5, 30.0, 3.0),
    "max_iterations": integer(1, MAX_CLIPPING_ITERS, 6),
    "create_corrective_keys": boolean(False),
    "mask_covered_body": boolean(False),
    "mask_group": nullable(text(64)),
    "preserve_rigid_islands": boolean(True),
}, ["body_object"])

CLOTH_REFIT_EXPORT_TOGGLE_SCHEMA = obj({
    "body_object": POINTER,
    "armature": NULLABLE_POINTER,
    "export_mode": enum(EXPORT_MODES, "BOTH"),
    "shape_key_name": nullable(text(64)),
    "sync_body_shape_keys": boolean(True),
    "toggle_property": nullable(text(64)),
    "default_visible": boolean(True),
    "mask_covered_body": boolean(True),
    "mask_group": nullable(text(64)),
    "mask_modifier": nullable(text(64)),
}, ["body_object"])

CLOTH_REFIT_SCHEMAS = {
    "cloth_refit_avatar": CLOTH_REFIT_AVATAR_SCHEMA,
    "cloth_refit_clipping_fix": CLOTH_REFIT_CLIPPING_FIX_SCHEMA,
    "cloth_refit_export_toggle": CLOTH_REFIT_EXPORT_TOGGLE_SCHEMA,
}

CLOTH_REFIT_KINDS = frozenset(CLOTH_REFIT_SCHEMAS)

CLOTH_REFIT_MUTATIONS = {
    "cloth_refit_avatar": ("object", "mesh", "modifiers", "vertex_groups"),
    "cloth_refit_clipping_fix": ("object", "mesh", "modifiers", "vertex_groups"),
    "cloth_refit_export_toggle": ("object", "mesh", "modifiers", "vertex_groups"),
}

CLOTH_REFIT_NOTES = {
    "cloth_refit_avatar": (
        "cloth_refit_avatar: profile-free refit of target garment mesh onto body_object (optional source_body & "
        "armature). Auto-aligns proportions and A/T rest pose, runs XPBD cloth collision with clearance_mm/ease_mm/"
        "hem_offset_mm/pin_groups, transfers smoothed bone weights with rigid-island preservation & 4-bone cap."
    ),
    "cloth_refit_clipping_fix": (
        "cloth_refit_clipping_fix: sweeps deterministic multi-pose test battery (and optional frame_start..frame_end) "
        "on target garment vs body_object, fixes penetration via REST_PUSH, pose-driven CORRECTIVE_KEYS, BODY_MASK, "
        "or HYBRID, and returns exact pre/post clipped counts and max_penetration_mm."
    ),
    "cloth_refit_export_toggle": (
        "cloth_refit_export_toggle: saves non-destructive Shape Key (SHAPE_KEY Refit_<Avatar>, ORIGINAL_KEY "
        "Original_Fit, or BOTH) with body shape_key_sync, and/or wires avatar TOGGLE property driving garment "
        "visibility and covered-body MASK modifier."
    ),
}


def canonical_cloth_refit_avatar(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] == target:
        raise ValueError("cloth_refit_avatar body_object must differ from target garment")
    if params["source_body"] is not None and params["source_body"] in (target, params["body_object"]):
        raise ValueError("cloth_refit_avatar source_body must differ from target garment and body_object")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("cloth_refit_avatar armature must differ from target garment")
    sk_name = params.get("shape_key_name")
    if sk_name is not None and str(sk_name).strip() == "Basis":
        raise ValueError("cloth_refit_avatar shape_key_name cannot be 'Basis'")


def canonical_cloth_refit_clipping_fix(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] == target:
        raise ValueError("cloth_refit_clipping_fix body_object must differ from target garment")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("cloth_refit_clipping_fix armature must differ from target garment")
    fs, fe = params["frame_start"], params["frame_end"]
    if (fs is None) != (fe is None):
        raise ValueError("cloth_refit_clipping_fix requires both frame_start and frame_end when setting a frame range")
    if fs is not None and fe < fs:
        raise ValueError("cloth_refit_clipping_fix frame_end must be greater than or equal to frame_start")
    if fs is not None and ((fe - fs) // max(1, params["frame_step"]) + 1) > MAX_CLIPPING_POSES:
        raise ValueError("cloth_refit_clipping_fix frame range produces more than %d sampled frames" % MAX_CLIPPING_POSES)


def canonical_cloth_refit_export_toggle(result, _raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] == target:
        raise ValueError("cloth_refit_export_toggle body_object must differ from target garment")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("cloth_refit_export_toggle armature must differ from target garment")
    sk_name = params.get("shape_key_name")
    if sk_name is not None and str(sk_name).strip() == "Basis":
        raise ValueError("cloth_refit_export_toggle shape_key_name cannot be 'Basis'")


def cloth_refit_spec_rules():
    return {
        "cloth_refit_avatar": canonical_cloth_refit_avatar,
        "cloth_refit_clipping_fix": canonical_cloth_refit_clipping_fix,
        "cloth_refit_export_toggle": canonical_cloth_refit_export_toggle,
    }


def cloth_refit_references(operation):
    kind, params = operation["kind"], operation["parameters"]
    if kind not in CLOTH_REFIT_KINDS:
        return []
    refs = [params["body_object"]]
    if kind == "cloth_refit_avatar" and params.get("source_body") is not None:
        refs.append(params["source_body"])
    if params.get("armature") is not None:
        refs.append(params["armature"])
    return refs


def cloth_refit_writes_body(kind, params):
    if kind == "cloth_refit_clipping_fix":
        return bool(params.get("mask_covered_body")) or params.get("fix_mode") == "BODY_MASK"
    if kind == "cloth_refit_export_toggle":
        mode = params.get("export_mode", "BOTH")
        return mode in ("TOGGLE", "BOTH")
    return False


def cloth_refit_written_extra(operation):
    kind, params = operation["kind"], operation["parameters"]
    if kind not in CLOTH_REFIT_KINDS:
        return []
    extra = []
    if cloth_refit_writes_body(kind, params):
        extra.append(params["body_object"])
    if kind == "cloth_refit_export_toggle" and params.get("export_mode") in ("TOGGLE", "BOTH"):
        if params.get("armature") is not None:
            extra.append(params["armature"])
    return extra


def cloth_refit_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in CLOTH_REFIT_KINDS:
        return v, e, f
    if kind == "cloth_refit_avatar":
        steps = max(0, int(params.get("sim_steps", 18)))
        w_iters = max(0, int(params.get("weight_smooth_iters", 4))) if params.get("transfer_weights", True) else 0
        mult = max(1, 1 + (steps // 6) + (w_iters // 4))
        return v * mult, e * mult, f * mult
    if kind == "cloth_refit_clipping_fix":
        poses = 1 + len(POSE_PROFILES.get(params.get("pose_profile", "STANDARD"), POSE_PROFILES["STANDARD"]))
        fs, fe = params.get("frame_start"), params.get("frame_end")
        if fs is not None and fe is not None and fe >= fs:
            poses += ((int(fe) - int(fs)) // max(1, int(params.get("frame_step", 5)))) + 1
        iters = max(1, int(params.get("max_iterations", 6)))
        mult = max(1, poses + iters)
        return v * mult, e * mult, f * mult
    mult = 2 if (params.get("sync_body_shape_keys", True) or params.get("mask_covered_body", True)) else 1
    return v * mult, e * mult, f * mult
