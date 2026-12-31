# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed pure-Python specs, pose batteries, budgets, and validators for profile-free avatar clothing refit.

Imports NO ``bpy`` and NO ``numpy`` so bare system ``python3`` release gates and schema registries stay dependency-free.
"""

import hashlib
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
from .cloth_fabric_library import FABRIC_PRESETS, LAYER_ORDER_MAX, LAYER_ORDER_MIN
from .weight_inpaint_spec import ANATOMY_GUARD_MODES, INPAINT_MODES
from .cloth_refit_pose_spec import (  # noqa: F401
    BILATERAL_POSE_ROLES,
    POSE_DEFINITIONS,
    POSE_PROFILES,
    POSE_PROGRESSION_FAMILIES,
)

MAX_GARMENT_VERTS = 1_000_000
MAX_GARMENT_VERTS_DIRECT = 150_000
PROXY_CAGE_THRESHOLD = 40_000
MAX_BODY_VERTS = 250_000
# Allow up to one second of settling at the drape solver's 180 Hz cap.
# Default preview lengths and the step-dependent work budgets stay unchanged.
MAX_SIM_SUBSTEPS = 180
MAX_CLIPPING_POSES = 12
MAX_CLIPPING_ITERS = 16
MAX_BONE_INFLUENCES = 8
MAX_WEIGHT_WORK_BYTES = 128 * 1024 * 1024
MAX_BODY_SPARSE_K = 8

DRAPE_MODES = ("STANDARD", "PATTERN_PRESERVING")

DEFAULT_MASK_GROUP = "angelo_covered"
DEFAULT_MASK_MODIFIER = "angelo_hide_covered"
ORIG_COORDS_ATTR = "angelo_refit_orig_co"
ORIG_FP_PROP = "angelo_refit_last_fp"
REFIT_KEY_PROP = "angelo_refit_export_key"
REFIT_KEYS_MAP_PROP = "angelo_refit_avatar_keys"

ALIGN_MODES = ("AUTO", "BODY_FRAME", "NONE")
FIT_PRESETS = ("SNUG", "STANDARD", "LOOSE")
FIT_PRESET_CLEARANCE_MM = read_only.frozen({"SNUG": 2.0, "STANDARD": 3.5, "LOOSE": 7.5})
FIT_PRESET_EASE_MM = read_only.frozen({"SNUG": 0.0, "STANDARD": 3.5, "LOOSE": 12.0})
FIT_PRESET_STIFFNESS = read_only.frozen({"SNUG": 0.90, "STANDARD": 0.78, "LOOSE": 0.62})
FIT_PRESET_BEND_STIFFNESS = read_only.frozen({"SNUG": 0.42, "STANDARD": 0.30, "LOOSE": 0.18})

CLIPPING_FIX_MODES = ("REST_PUSH", "CORRECTIVE_KEYS", "BODY_MASK", "HYBRID")
EXPORT_MODES = ("SHAPE_KEY", "ORIGINAL_KEY", "TOGGLE", "BOTH")
POSE_BATTERY_PROFILES = ("STANDARD", "PRE_SIM_SCREEN", "UPPER_BODY", "LOWER_BODY", "FULL", "EXTENDED")
WEIGHT_TRANSFER_MODES = ("ROBUST_INPAINT", "GEODESIC", "SURFACE")

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_]+")


def sanitize_slug(raw, fallback="garment", max_len=42):
    """Turn an arbitrary Blender object name into a collision-safe ASCII identifier slug.

    Pure-ASCII names keep clean readable slugs; names containing non-ASCII (e.g. CJK) characters
    append a short deterministic 4-hex suffix so distinct localized names never collide.
    """
    raw_s = str(raw or "")
    cleaned = _SLUG_RE.sub("_", raw_s).strip("_")
    has_non_ascii = any(ord(ch) > 127 for ch in raw_s)
    if has_non_ascii:
        h4 = hashlib.sha1(raw_s.encode("utf-8")).hexdigest()[:4]
        base = cleaned if cleaned else fallback
        room = max(1, int(max_len) - 5)
        return ("%s_%s" % (base[:room].rstrip("_") or fallback[:room], h4))[:max_len]
    return (cleaned[:max_len] if cleaned else fallback)


def refit_shape_key_name(avatar_name, custom_name=None, *, original_key=False):
    """Canonical non-destructive Shape Key name (<= 63 chars for Blender RNA)."""
    if custom_name and str(custom_name).strip():
        cleaned = str(custom_name).strip()[:63]
        if cleaned == "Basis":
            raise ValueError("Shape key name cannot be 'Basis'")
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
    "weight_transfer_mode": enum(WEIGHT_TRANSFER_MODES, "GEODESIC"),
    "inpaint_mode": enum(INPAINT_MODES, "POINT"),
    "anatomy_guard": enum(ANATOMY_GUARD_MODES, "AUTO"),
    "transfer_mask": nullable(text(64)),
    "invert_transfer_mask": boolean(False),
    "inpaint_mask": nullable(text(64)),
    "invert_inpaint_mask": boolean(False),
    "inpaint_threshold": number(0.0, 1.0, 0.5),
    "max_distance": nullable(number(0.0005, 5.0)),
    "max_normal_angle": number(5.0, 175.0, 60.0),
    "smooth_strength": number(0.0, 1.0, 0.25),
    "weight_smooth_iters": integer(0, 20, 4),
    "preserve_rigid_islands": boolean(True),
    "max_bone_influences": integer(0, MAX_BONE_INFLUENCES, 4),
    "fabric_preset": nullable(enum(FABRIC_PRESETS)),
    "variant_seed": integer(0, 999999, 0),
    "tag_spring_chains": boolean(False),
    "store_as_shape_key": boolean(False),
    "shape_key_name": nullable(text(64)),
}, ["body_object"])

CLOTH_REFIT_MULTILAYER_SCHEMA = obj({
    "body_object": POINTER,
    "garments": dict(array(POINTER, 1, 6), uniqueItems=True),
    "source_body": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    "layer_orders": array(integer(LAYER_ORDER_MIN, LAYER_ORDER_MAX), 0, 7, []),
    "fabric_presets": array(enum(FABRIC_PRESETS), 0, 7, []),
    "align_mode": enum(ALIGN_MODES, "AUTO"),
    "match_rest_pose": boolean(True),
    "layer_gap_mm": number(0.3, 12.0, 1.8),
    "clearance_mm": nullable(number(0.0, 40.0)),
    "ease_mm": number(-5.0, 40.0, 0.0),
    "hem_offset_mm": number(-150.0, 150.0, 0.0),
    "pin_groups": dict(array(text(64), 0, 8, []), uniqueItems=True),
    "sim_steps": integer(0, MAX_SIM_SUBSTEPS, 24),
    "variant_seed": integer(0, 999999, 0),
    "self_collision": boolean(True),
    "transfer_weights": boolean(True),
    "weight_transfer_mode": enum(WEIGHT_TRANSFER_MODES, "GEODESIC"),
    "inpaint_mode": enum(INPAINT_MODES, "POINT"),
    "anatomy_guard": enum(ANATOMY_GUARD_MODES, "AUTO"),
    "transfer_mask": nullable(text(64)),
    "invert_transfer_mask": boolean(False),
    "inpaint_mask": nullable(text(64)),
    "invert_inpaint_mask": boolean(False),
    "inpaint_threshold": number(0.0, 1.0, 0.5),
    "max_distance": nullable(number(0.0005, 5.0)),
    "max_normal_angle": number(5.0, 175.0, 60.0),
    "smooth_strength": number(0.0, 1.0, 0.25),
    "weight_smooth_iters": integer(0, 20, 4),
    "preserve_rigid_islands": boolean(True),
    "max_bone_influences": integer(0, MAX_BONE_INFLUENCES, 4),
    "tag_spring_chains": boolean(False),
}, ["body_object", "garments"])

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
    "scan_only": boolean(False),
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
    "cloth_refit_multilayer": CLOTH_REFIT_MULTILAYER_SCHEMA,
    "cloth_refit_clipping_fix": CLOTH_REFIT_CLIPPING_FIX_SCHEMA,
    "cloth_refit_export_toggle": CLOTH_REFIT_EXPORT_TOGGLE_SCHEMA,
}

CLOTH_REFIT_KINDS = frozenset(CLOTH_REFIT_SCHEMAS)

CLOTH_REFIT_MUTATIONS = {
    "cloth_refit_avatar": ("object", "mesh", "modifiers", "vertex_groups"),
    "cloth_refit_multilayer": ("object", "mesh", "modifiers", "vertex_groups"),
    "cloth_refit_clipping_fix": ("object", "mesh", "modifiers", "vertex_groups"),
    "cloth_refit_export_toggle": ("object", "mesh", "modifiers", "vertex_groups"),
}

CLOTH_REFIT_NOTES = {
    "cloth_refit_avatar": (
        "cloth_refit_avatar: profile-free refit of target garment mesh onto body_object (optional source_body, "
        "armature, fabric_preset, variant_seed). Auto-aligns proportions and A/T rest pose, runs XPBD cloth "
        "collision, transfers bone weights (GEODESIC default, SURFACE, or ROBUST_INPAINT harmonic inpainting "
        "with double-wall coupling and Transfer/Inpaint masks). Saves fabric_preset on the garment. For example, "
        "use JACKET_LEATHER, SATIN_WEAVE, SILK_SATIN_88, SILK_CHIFFON, COTTON_JERSEY, or HEAVY_DENIM. Shading is separate."
    ),
    "cloth_refit_multilayer": (
        "cloth_refit_multilayer: simultaneously drapes target + additional stacked garments onto body_object using "
        "L0..L4 layer_orders, coupled inter-layer & self-collision, seeded settled variants, weight transfer "
        "(GEODESIC, SURFACE, or ROBUST_INPAINT), and optional spring-bone hem tagging. Supply fabric_presets in "
        "target-first order followed by the listed garments, one preset per mesh."
    ),
    "cloth_refit_clipping_fix": (
        "cloth_refit_clipping_fix: sweeps deterministic multi-pose test battery (and optional frame_start..frame_end) "
        "on target garment vs body_object, fixes penetration via REST_PUSH, pose-driven CORRECTIVE_KEYS, BODY_MASK, "
        "or HYBRID (or scan_only=True for non-mutating diagnostics), and returns exact pre/post clipped counts and "
        "max_penetration_mm. Pass armature explicitly in parameters whenever body_object is rigged."
    ),
    "cloth_refit_export_toggle": (
        "cloth_refit_export_toggle: saves non-destructive Shape Key (SHAPE_KEY Refit_<Avatar>, ORIGINAL_KEY "
        "Original_Fit, or BOTH) with body shape_key_sync, and/or wires avatar TOGGLE property driving garment "
        "visibility and covered-body MASK modifier. Pass armature explicitly to attach the toggle to the rig."
    ),
}


def _enforce_mask_mode_contract(params, raw):
    """Never silently ignore explicit Transfer/Inpaint masks under non-robust weight modes (Astra P0-08)."""
    has_mask = bool((params.get("transfer_mask") or "").strip() or (params.get("inpaint_mask") or "").strip())
    if not has_mask or params.get("weight_transfer_mode") == "ROBUST_INPAINT":
        return
    raw_p = raw.get("parameters") if isinstance(raw, dict) else None
    if isinstance(raw_p, dict) and "weight_transfer_mode" in raw_p:
        raise ValueError("transfer_mask and inpaint_mask require weight_transfer_mode='ROBUST_INPAINT'")
    params["weight_transfer_mode"] = "ROBUST_INPAINT"


def canonical_cloth_refit_avatar(result, raw=None):
    params, target = result["parameters"], result["target"]
    if params["body_object"] == target:
        raise ValueError("cloth_refit_avatar body_object must differ from target garment")
    if params["source_body"] is not None and params["source_body"] in (target, params["body_object"]):
        raise ValueError("cloth_refit_avatar source_body must differ from target garment and body_object")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("cloth_refit_avatar armature must differ from target garment")
    sk_name = params.get("shape_key_name")
    if sk_name is not None and str(sk_name).strip() == "Basis":
        raise ValueError("Shape key name cannot be 'Basis' for cloth_refit_avatar")
    _enforce_mask_mode_contract(params, raw)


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
        raise ValueError("Shape key name cannot be 'Basis' for cloth_refit_export_toggle")


def canonical_cloth_refit_multilayer(result, raw=None):
    params, target = result["parameters"], result["target"]
    body = params["body_object"]
    if body == target:
        raise ValueError("cloth_refit_multilayer body_object must differ from target garment")
    if params["source_body"] is not None and params["source_body"] in (target, body):
        raise ValueError("cloth_refit_multilayer source_body must differ from target garment and body_object")
    if params["armature"] is not None and params["armature"] == target:
        raise ValueError("cloth_refit_multilayer armature must differ from target garment")
    garments = params["garments"]
    for ref in garments:
        if ref in (target, body, params["source_body"], params["armature"]):
            raise ValueError("cloth_refit_multilayer garments must be distinct from target, body_object, source_body, and armature")
    total_g = 1 + len(garments)
    if params["layer_orders"] and len(params["layer_orders"]) != total_g:
        raise ValueError("cloth_refit_multilayer layer_orders length must match total garments (%d)" % total_g)
    if params["fabric_presets"] and len(params["fabric_presets"]) != total_g:
        raise ValueError("cloth_refit_multilayer fabric_presets length must match total garments (%d)" % total_g)
    _enforce_mask_mode_contract(params, raw)


def cloth_refit_spec_rules():
    return {
        "cloth_refit_avatar": canonical_cloth_refit_avatar,
        "cloth_refit_multilayer": canonical_cloth_refit_multilayer,
        "cloth_refit_clipping_fix": canonical_cloth_refit_clipping_fix,
        "cloth_refit_export_toggle": canonical_cloth_refit_export_toggle,
    }


def cloth_refit_references(operation):
    kind, params = operation["kind"], operation["parameters"]
    if kind not in CLOTH_REFIT_KINDS:
        return []
    refs = [params["body_object"]]
    if kind == "cloth_refit_multilayer":
        refs.extend(params.get("garments") or ())
    if kind in ("cloth_refit_avatar", "cloth_refit_multilayer") and params.get("source_body") is not None:
        refs.append(params["source_body"])
    if params.get("armature") is not None:
        refs.append(params["armature"])
    return refs


def cloth_refit_writes_body(kind, params):
    if kind == "cloth_refit_clipping_fix":
        if params.get("scan_only"):
            return False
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
    if kind == "cloth_refit_multilayer":
        extra.extend(params.get("garments") or ())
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
    if kind in ("cloth_refit_avatar", "cloth_refit_multilayer"):
        steps = max(0, int(params.get("sim_steps", 18)))
        w_iters = max(0, int(params.get("weight_smooth_iters", 4))) if params.get("transfer_weights", True) else 0
        layers_n = (1 + len(params.get("garments") or ())) if kind == "cloth_refit_multilayer" else 1
        mult = max(1, (1 + (steps // 6) + (w_iters // 4)) * layers_n)
        return v * mult, e * mult, f * mult
    if kind == "cloth_refit_clipping_fix":
        poses = 1 + len(POSE_PROFILES.get(params.get("pose_profile", "STANDARD"), POSE_PROFILES["STANDARD"]))
        fs, fe = params.get("frame_start"), params.get("frame_end")
        if fs is not None and fe is not None and fe >= fs:
            poses += ((int(fe) - int(fs)) // max(1, int(params.get("frame_step", 5)))) + 1
        iters = 1 if params.get("scan_only") else max(1, int(params.get("max_iterations", 6)))
        mult = max(1, poses + iters)
        return v * mult, e * mult, f * mult
    mult = 2 if (params.get("sync_body_shape_keys", True) or params.get("mask_covered_body", True)) else 1
    return v * mult, e * mult, f * mult
