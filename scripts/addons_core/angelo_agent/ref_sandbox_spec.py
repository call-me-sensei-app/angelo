# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python specs, typed schemas, and feature guide for Angelo Reference & Fold Sandbox.

Strictly ``NO_NUMPY_OK`` (imports NO ``bpy`` and NO ``numpy``) so host tests, schemas,
UI cards, and release gates stay dependency-free.
"""

from types import MappingProxyType

from .action_schema_types import (
    ALIAS,
    NULLABLE_POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)
from .feature_guide_types import Guide, H
from .ref_sandbox_presets import (  # noqa: F401
    BODY_POSE_KEYS,
    BODY_POSE_PRESETS,
    BOTTOM_GARMENT_KEYS,
    BOTTOM_POSE_CHOICES,
    BOTTOM_POSE_KEYS,
    FIT_EASE_MM,
    GARMENT_KEYS,
    GARMENT_SHORTCUTS,
    HAND_POSE_CHOICES,
    HAND_POSE_KEYS,
    HAND_POSE_PRESETS,
    LIGHT_PRESET_RIGS,
    TOP_GARMENT_KEYS,
    TOP_POSE_CHOICES,
    TOP_POSE_KEYS,
)

REF_SANDBOX_PROP = "angelo_ref_sandbox"
REF_ROLE_PROP = "angelo_ref_role"
REF_LOOK_PROP = "angelo_ref_look"
REF_LIGHT_PREFIX = "Angelo_RefLight_"

SUBJECTS = ("HANDS", "TOPS", "BOTTOMS", "POSES")
SUBJECT_CHOICES = (("POSES", "Poses"), ("HANDS", "Hands"), ("TOPS", "Tops"), ("BOTTOMS", "Bottoms"))

HAND_MODES = ("ONE_HAND", "BOTH_HANDS")
HAND_MODE_CHOICES = (("ONE_HAND", "One Hand"), ("BOTH_HANDS", "Both Hands"))
HAND_SIDES = ("RIGHT", "LEFT", "BOTH")
HAND_SINGLE_SIDE_CHOICES = (("RIGHT", "Right"), ("LEFT", "Left"))
HAND_STYLES = ("REALISTIC", "BJD", "PLANAR")
HAND_STYLE_CHOICES = (("REALISTIC", "Realistic"), ("BJD", "BJD"), ("PLANAR", "Planar"))
HAND_FINGERS = ("thumb", "index", "middle", "ring", "little")
HAND_FINGER_CHOICES = (
    ("thumb", "Thumb"), ("index", "Index"), ("middle", "Middle"),
    ("ring", "Ring"), ("little", "Pinky"),
)
HAND_JOINTS = ("MCP", "PIP", "DIP")
HAND_JOINT_CHOICES = (("MCP", "MCP"), ("PIP", "PIP"), ("DIP", "DIP"))
HAND_JOINT_INDEX = MappingProxyType({"MCP": 0, "PIP": 1, "DIP": 2})

CUT_MODES = ("MENS", "WOMENS")
CUT_CHOICES = (("MENS", "Men's"), ("WOMENS", "Women's"))
FIT_MODES = ("SLIM", "REGULAR", "LOOSE")
FIT_CHOICES = (("SLIM", "Slim"), ("REGULAR", "Regular"), ("LOOSE", "Loose"))
SLEEVE_MODES = ("LONG", "SHORT")
WIND_DIRS = ("FRONT", "LEFT", "BACK", "RIGHT")
WIND_DIR_CHOICES = (("FRONT", "Front"), ("LEFT", "Left"), ("BACK", "Back"), ("RIGHT", "Right"))
LIMB_TOP_CHOICES = (("R_ARM", "R-Arm"), ("L_ARM", "L-Arm"), ("TORSO", "Torso"))
LIMB_BOTTOM_CHOICES = (("R_LEG", "R-Leg"), ("L_LEG", "L-Leg"), ("TORSO", "Torso"))
SHADING_MODES = ("DEFAULT", "NOTAN", "LINE_ART", "DEPTH")
SHADING_CHOICES = (("DEFAULT", "Default"), ("NOTAN", "Notan"), ("LINE_ART", "Line Art"), ("DEPTH", "Depth"))
LIGHT_PRESETS = ("REMBRANDT", "SIDE", "FRONT", "TOP", "UNDER", "BACKLIGHT")
LIGHT_PRESET_CHOICES = (
    ("REMBRANDT", "Rembrandt"), ("SIDE", "Side"), ("FRONT", "Front"),
    ("TOP", "Top"), ("UNDER", "Under"), ("BACKLIGHT", "Backlight"),
)
CAMERA_VIEWS = ("FRONT", "THREE_QUARTER", "SIDE", "BACK", "LEFT", "RIGHT", "PALM", "THUMB", "PINKY")
EXPORT_PACK_MODES = ("SINGLE", "PASS_PACK", "MULTI_ANGLE_PACK")

_FINGER_OVERRIDE = obj({
    "finger": enum(HAND_FINGERS, "index"),
    "joint": enum(HAND_JOINTS, "MCP"),
    "flex": number(-30.0, 110.0, 0.0),
    "spread": number(-25.0, 70.0, 0.0),
    "twist": number(-30.0, 30.0, 0.0),
}, ["finger", "joint"])

REF_SANDBOX_STAGE_SCHEMA = obj({
    "alias": ALIAS,
    "name": text(64, default="Reference Sandbox"),
    "subject": enum(SUBJECTS, "TOPS"),
    "body_object": NULLABLE_POINTER,
    "armature": NULLABLE_POINTER,
    "hand_mode": enum(HAND_MODES, "ONE_HAND"),
    "hand_side": enum(("RIGHT", "LEFT"), "RIGHT"),
    "hand_style": enum(HAND_STYLES, "REALISTIC"),
    "hand_pose": enum(HAND_POSE_KEYS, "RELAXED"),
    "garment": enum(GARMENT_KEYS, "SHIRT"),
    "cut": enum(CUT_MODES, "MENS"),
    "fit": enum(FIT_MODES, "REGULAR"),
    "sleeves": enum(SLEEVE_MODES, "LONG"),
    "skirt_length": number(0.0, 1.0, 0.5),
    "unbutton_top": integer(0, 7, 0),
    "stiffness": number(0.0, 1.0, 0.5),
    "creases": number(0.0, 1.0, 0.5),
    "body_pose": enum(BODY_POSE_KEYS, "STAND"),
    "pose_id": nullable(text(64)),
    "mirror": boolean(False),
    "blend_factor": number(0.0, 1.0, 1.0),
    "partner_armature": NULLABLE_POINTER,
    "shading": enum(SHADING_MODES, "DEFAULT"),
    "lighting": enum(LIGHT_PRESETS, "REMBRANDT"),
    "sim_steps": integer(0, 48, 18),
}, ["alias"])

REF_SANDBOX_POSE_SCHEMA = obj({
    "subject": enum(SUBJECTS, "TOPS"),
    "armature": NULLABLE_POINTER,
    "partner_armature": NULLABLE_POINTER,
    "body_object": NULLABLE_POINTER,
    "garment_object": NULLABLE_POINTER,
    "hand_side": enum(HAND_SIDES, "BOTH"),
    "hand_pose": nullable(enum(HAND_POSE_KEYS)),
    "curl_scale": number(0.0, 1.5, 1.0),
    "spread_scale": number(0.0, 1.5, 1.0),
    "finger_overrides": array(_FINGER_OVERRIDE, 0, 15, []),
    "body_pose": nullable(enum(BODY_POSE_KEYS)),
    "pose_id": nullable(text(64)),
    "mirror": boolean(False),
    "blend_factor": number(0.0, 1.0, 1.0),
    "stiffness": number(0.0, 1.0, 0.5),
    "creases": number(0.0, 1.0, 0.5),
    "unbutton_top": integer(0, 7, 0),
    "wind_speed": number(0.0, 1.0, 0.0),
    "wind_dir": enum(WIND_DIRS, "FRONT"),
    "redrape": boolean(False),
    "sim_steps": integer(0, 48, 18),
    "save_fold_name": nullable(text(48)),
    "load_fold_name": nullable(text(48)),
}, [])

REF_SANDBOX_LOOK_SCHEMA = obj({
    "shading": enum(SHADING_MODES, "DEFAULT"),
    "shadow_threshold": number(0.05, 0.95, 0.48),
    "line_width_mm": number(0.2, 4.0, 1.1),
    "lighting": nullable(enum(LIGHT_PRESETS)),
    "camera_view": nullable(enum(CAMERA_VIEWS)),
    "lens_mm": number(20.0, 135.0, 50.0),
    "capture_path": nullable(text(260)),
    "export_pack": enum(EXPORT_PACK_MODES, "SINGLE"),
    "output_dir": nullable(text(260)),
    "pose_description": nullable(text(512)),
    "resolution": integer(256, 2048, 768),
}, [])

REF_SANDBOX_SCHEMAS = {
    "ref_sandbox_stage": REF_SANDBOX_STAGE_SCHEMA,
    "ref_sandbox_pose": REF_SANDBOX_POSE_SCHEMA,
    "ref_sandbox_look": REF_SANDBOX_LOOK_SCHEMA,
}
REF_SANDBOX_CREATE_KINDS = frozenset({"ref_sandbox_stage"})
REF_SANDBOX_SCENE_KINDS = frozenset()
REF_SANDBOX_GEOMETRY_KEEPS = frozenset()
REF_SANDBOX_CREATES = {"ref_sandbox_stage": ("object", "mesh", "armature", "materials")}
REF_SANDBOX_MUTATIONS = {
    "ref_sandbox_stage": ("object", "mesh", "armature", "materials"),
    "ref_sandbox_pose": ("object", "mesh", "pose"),
    "ref_sandbox_look": ("object", "mesh", "materials", "modifiers"),
}
REF_SANDBOX_NOTES = {
    "ref_sandbox_stage": (
        "ref_sandbox_stage: zero-setup Reference & Fold Sandbox stage. Spawns a full-body 3D pose mannequin "
        "or two-character Duo pair (POSES: 84 curated starter poses via pose_id, mirror, blend_factor), a rigged "
        "studio hand (HANDS: REALISTIC/BJD/PLANAR, ONE_HAND/BOTH_HANDS), or rigged mannequin + live-draped "
        "garment (TOPS/BOTTOMS) with study shading (DEFAULT/NOTAN/LINE_ART/DEPTH) and lighting in one step."
    ),
    "ref_sandbox_pose": (
        "ref_sandbox_pose: pose full-body mannequins or custom rigs from the 84-pose 3D Starter Pose Bank "
        "(POSES + pose_id/mirror/blend_factor/partner_armature), pose hands (16 presets + finger overrides), "
        "or pose a clothed mannequin with live cloth re-drape and fold Shape Key snapshots."
    ),
    "ref_sandbox_look": (
        "ref_sandbox_look: switch artist study shading (DEFAULT/NOTAN/LINE_ART/DEPTH), 6 studio lighting presets, "
        "canonical camera framing (FRONT/THREE_QUARTER/SIDE/BACK/LEFT/RIGHT/PALM/THUMB/PINKY), PNG capture, "
        "and 1-click Control Reference Pack export (export_pack=PASS_PACK [Clay+LineArt+Depth] or "
        "MULTI_ANGLE_PACK [Front+3/4+Side x Clay+LineArt+Depth + manifest.json])."
    ),
}


def ref_sandbox_spec_rules():
    def _check_stage(result, _raw=None):
        p = result["parameters"]
        subj = p["subject"]
        garment = p["garment"]
        if subj in ("TOPS", "BOTTOMS") and GARMENT_SHORTCUTS[garment]["subject"] != subj:
            raise ValueError(f"garment {garment!r} does not match subject {subj!r}")

    def _check_pose(result, _raw=None):
        p = result["parameters"]
        if p.get("save_fold_name") and p.get("load_fold_name"):
            raise ValueError("Specify either save_fold_name or load_fold_name, not both")

    return {"ref_sandbox_stage": _check_stage, "ref_sandbox_pose": _check_pose}


def ref_sandbox_references(op):
    if op.get("kind") not in REF_SANDBOX_SCHEMAS:
        return []
    p = op.get("parameters") or {}
    return [p[k] for k in ("body_object", "armature", "partner_armature", "garment_object") if p.get(k) is not None]


def ref_sandbox_work_counts(kind, _params, base_counts):
    v, e, f = base_counts
    if kind == "ref_sandbox_stage":
        return max(v, 3600), max(e, 7200), max(f, 3600)
    return v, e, f


REF_SANDBOX_GUIDE = Guide(
    "ref_sandbox",
    "Reference & Fold Sandbox (3D Pose Gallery, Hands, Live Clothing Folds, Notan, Line Art & Depth)",
    "Zero-setup 3D artist reference and quick-drape sandbox: stage full-body sculpted mannequins or two-character "
    "Duo pairs from the 84-pose 3D Starter Pose Bank (POSES), pose 1 or 2 rigged hands (16 presets, "
    "Realistic/BJD/Planar, finger sliders), or pose rigged mannequins and custom characters wearing live-draping "
    "tops and bottoms (Shirt/Coat/Hoodie/Skirts/Trousers) with Stiffness, Creases, Wind, Unbutton, Fold Snapshots, "
    "Notan 2-tone value shading, Line Art outlines, linear Depth pass, 6 studio lighting presets, 3/4 & Side views, "
    "and 1-click Clay+LineArt+Depth Ref Pack export.",
    "Chat bar §1; View > Angelo > Model > Reference Studio; F3 > Reference Studio.",
    "Use ref_sandbox_stage to spawn a ready-to-pose full-body/Duo mannequin (subject='POSES', pose_id=...), "
    "hand, or clothed mannequin in one step; ref_sandbox_pose to switch poses (84 starter poses + mirror/blend, "
    "16 hand presets, or live cloth re-drape & fold Shape Keys); and ref_sandbox_look for Default/Notan/Line Art/"
    "Depth shading, lighting presets, canonical 3/4 & Side views, PNG capture, and PASS_PACK/MULTI_ANGLE_PACK export.",
    paths=(("Model", "Reference Studio"),),
    examples=(
        {"operation": {"kind": "ref_sandbox_stage", "target": None, "parameters": {
            "alias": "ref_pose", "subject": "POSES", "pose_id": "contrapposto_classic", "shading": "DEFAULT"}}},
        {"operation": {"kind": "ref_sandbox_stage", "target": None, "parameters": {
            "alias": "ref_top", "subject": "TOPS", "garment": "SHIRT", "body_pose": "ARM_UP", "shading": "NOTAN"}}},
        {"operation": {"kind": "ref_sandbox_pose", "target": H, "parameters": {
            "subject": "HANDS", "hand_pose": "VICTORY", "hand_side": "RIGHT"}}},
        {"operation": {"kind": "ref_sandbox_look", "target": H, "parameters": {
            "shading": "DEPTH", "camera_view": "THREE_QUARTER", "export_pack": "PASS_PACK", "output_dir": "ref_pack"}}},
    ),
    menu=("ref_sandbox",),
    doc="reference_sandbox",
    heading="Reference & Fold Sandbox",
    requires=("angelo.ref_sandbox_card",),
    suggest="The person wants 3D pose references (single or two-person duo), Clay/Line Art/Depth control packs, quick clothing folds, live pose-coupled draping, static hand poses, or Notan/Line Art reference.",
)
