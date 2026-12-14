# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schemas and pure-Python helpers for Tactile Hand Feel & Full-Body Puppet Posing (no bpy, no numpy)."""

import math
import re
from types import MappingProxyType

from .action_schema_types import (
    NULLABLE_POINTER, POINTER, array, boolean, enum, integer, nullable, number, obj, text, vector,
)

MAX_CONSTRAINT_SLOTS = 16
MAX_CONSTRAINTS = 16
MAX_SENSE_PROPS = 8
MAX_PLANT_FRAMES = 250

TACTILE_HAND_MODES = ("SURFACE_DRAPE", "POWER_GRASP", "PINCH_GRASP", "RESOLVE", "RELEASE")
TACTILE_HAND_SIDES = ("LEFT", "RIGHT", "BOTH")

PUPPET_OPERATIONS = ("SOLVE_POSE", "PLANT_FEET", "FIT_GROUND", "PASTE_MIRRORED", "TWEEN_POSE")
CONSTRAINT_KINDS = ("POSITION", "ROTATION", "LOOK_AT", "FREEZE", "LOCK")
PUPPET_ROLES = (
    "Hips", "Spine", "Chest", "UpperChest", "Neck", "Head",
    "LeftShoulder", "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightShoulder", "RightUpperArm", "RightLowerArm", "RightHand",
    "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", "LeftToes",
    "RightUpperLeg", "RightLowerLeg", "RightFoot", "RightToes",
)
LOOK_AT_ROLES = ("Hips", "Chest", "Head")
FOOT_CONTACT_MODES = ("AUTO", "FLAT", "TOE_PIVOT", "HEEL_PIVOT", "OFF")
TWEEN_MODES = ("BREAKDOWN", "PUSH", "RELAX", "BLEND_NEIGHBOR")

SLOT_COST = MappingProxyType({
    "POSITION": 1,
    "LOOK_AT": 1,
    "ROTATION": 2,
    "FREEZE": 1,
    "LOCK": 1,
})

# Anatomical phalanx flexion bounds in degrees (AAOS published hand ROM).
PHALANX_FLEX_LIMITS_DEG = MappingProxyType({
    "thumb": ((-20.0, 55.0), (-15.0, 65.0), (-15.0, 80.0)),
    "index": ((-20.0, 90.0), (0.0, 105.0), (0.0, 80.0)),
    "middle": ((-20.0, 90.0), (0.0, 105.0), (0.0, 80.0)),
    "ring": ((-20.0, 90.0), (0.0, 105.0), (0.0, 80.0)),
    "little": ((-20.0, 90.0), (0.0, 105.0), (0.0, 80.0)),
})

_MIRROR_PAIRS = (
    (re.compile(r"([._-])L$"), r"\1R"),
    (re.compile(r"([._-])R$"), r"\1L"),
    (re.compile(r"([._-])l$"), r"\1r"),
    (re.compile(r"([._-])r$"), r"\1l"),
    (re.compile(r"^Left([A-Z_]|$)"), r"Right\1"),
    (re.compile(r"^Right([A-Z_]|$)"), r"Left\1"),
    (re.compile(r"^left([a-zA-Z_]|$)"), r"right\1"),
    (re.compile(r"^right([a-zA-Z_]|$)"), r"left\1"),
    (re.compile(r"([._-])Left([._-]|$)"), r"\1Right\2"),
    (re.compile(r"([._-])Right([._-]|$)"), r"\1Left\2"),
)


def mirror_bone_name(name):
    """Return the bilateral mirror counterpart of ``name`` (or ``name`` itself for center bones)."""
    s = str(name or "")
    for pat, repl in _MIRROR_PAIRS:
        out, n = pat.subn(repl, s, count=1)
        if n:
            return out
    return s


def constraint_slot_count(constraints):
    """Count active constraint slots (POSITION/LOOK_AT/FREEZE/LOCK = 1 slot, ROTATION = 2 slots)."""
    total = 0
    for item in constraints or ():
        kind = str(item.get("kind", "POSITION"))
        total += SLOT_COST.get(kind, 1)
    return total


def validate_constraint_slots(constraints):
    """Validate constraint list entries and enforce the 16-slot active constraint cap."""
    items = list(constraints or ())
    if len(items) > MAX_CONSTRAINTS:
        raise ValueError("puppet_body_pose accepts at most %d constraints" % MAX_CONSTRAINTS)
    slots = constraint_slot_count(items)
    if slots > MAX_CONSTRAINT_SLOTS:
        raise ValueError("puppet_body_pose uses %d constraint slots; maximum is %d" % (slots, MAX_CONSTRAINT_SLOTS))
    for item in items:
        kind = item.get("kind", "POSITION")
        role = item.get("role", "")
        if kind == "LOOK_AT" and role not in LOOK_AT_ROLES:
            raise ValueError("LOOK_AT constraint only supports Hips, Chest, or Head (got %r)" % role)
        if kind in ("POSITION", "LOOK_AT") and item.get("target_xyz") is None:
            raise ValueError("%s constraint on %r requires target_xyz" % (kind, role))
        euler_deg = item.get("target_euler_deg")
        if euler_deg is not None:
            if kind != "ROTATION":
                raise ValueError("target_euler_deg is only valid for ROTATION constraints (got %r)" % kind)
            if not isinstance(euler_deg, (list, tuple)) or len(euler_deg) != 3:
                raise ValueError("ROTATION target_euler_deg on %r must be a 3-element [rx, ry, rz] list" % role)
            for comp in euler_deg:
                if isinstance(comp, bool) or not isinstance(comp, (int, float)) or not math.isfinite(float(comp)):
                    raise ValueError("ROTATION target_euler_deg on %r must contain finite numbers" % role)
                if not (-360.0 <= float(comp) <= 360.0):
                    raise ValueError("ROTATION target_euler_deg on %r must be within [-360, 360] degrees" % role)
    return slots


def evaluate_tween_scalar(prev_val, cur_val, next_val, mode="BREAKDOWN", factor=0.5):
    """Pure scalar evaluation of Breakdown, Push, Relax, and Blend-to-Neighbor tween modes.

    ``factor`` in [0, 1] interpolates normally; values in [-0.5, 1.5] apply overshoot.
    """
    p, c, n, t = float(prev_val), float(cur_val), float(next_val), float(factor)
    if mode == "BREAKDOWN":
        return p + (n - p) * t
    if mode == "PUSH":
        mid = 0.5 * (p + n)
        return mid + (c - mid) * (1.0 + (t - 0.5) * 2.0)
    if mode == "RELAX":
        mid = 0.5 * (p + n)
        blend = max(0.0, min(1.5, t))
        return c + (mid - c) * blend
    # BLEND_NEIGHBOR: t < 0.5 blends toward prev, t > 0.5 blends toward next
    if t < 0.5:
        w = (0.5 - t) * 2.0
        return c + (p - c) * w
    w = (t - 0.5) * 2.0
    return c + (n - c) * w


_CONSTRAINT_ITEM = obj({
    "role": enum(PUPPET_ROLES),
    "kind": enum(CONSTRAINT_KINDS, "POSITION"),
    "target_xyz": nullable(vector(limit=10000)),
    "target_euler_deg": nullable(array(number(-360.0, 360.0), 3, 3)),
    "weight": number(0.0, 1.0, 1.0),
}, ["role"])

TACTILE_HAND_FEEL_SCHEMA = obj({
    "mode": enum(TACTILE_HAND_MODES, "SURFACE_DRAPE"),
    "side": enum(TACTILE_HAND_SIDES, "RIGHT"),
    "props": dict(array(POINTER, 0, MAX_SENSE_PROPS, default=[]), uniqueItems=True),
    "auto_sense_radius_m": number(0.05, 1.5, 0.35),
    "target_wrist_world": nullable(vector(limit=10000)),
    "clearance_mm": number(0.0, 20.0, 1.5),
    "thumb_opposition": boolean(True),
    "spread_to_fit": boolean(True),
    "self_contact": boolean(False),
    "mesh": NULLABLE_POINTER,
    "keyframe": boolean(False),
}, [])

PUPPET_BODY_POSE_SCHEMA = obj({
    "operation": enum(PUPPET_OPERATIONS, "SOLVE_POSE"),
    "constraints": array(_CONSTRAINT_ITEM, 0, MAX_CONSTRAINTS, []),
    "world_offset": nullable(vector(limit=10000)),
    "foot_contact_mode": enum(FOOT_CONTACT_MODES, "AUTO"),
    "floor_collision": boolean(True),
    "ground_height": nullable(number(-1000.0, 1000.0)),
    "contact_tolerance_mm": number(0.5, 50.0, 5.0),
    "avoid_body_collision": boolean(True),
    "limits": boolean(True),
    "balance": boolean(True),
    "tween_mode": enum(TWEEN_MODES, "BREAKDOWN"),
    "tween_factor": number(-0.5, 1.5, 0.5),
    "follow_hips": boolean(False),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "keyframe": boolean(False),
    "label": nullable(text(64)),
}, [])

PUPPET_POSE_SCHEMAS = {
    "tactile_hand_feel": TACTILE_HAND_FEEL_SCHEMA,
    "puppet_body_pose": PUPPET_BODY_POSE_SCHEMA,
}

PUPPET_POSE_MUTATIONS = {
    "tactile_hand_feel": ("object", "pose", "animation"),
    "puppet_body_pose": ("object", "pose", "animation"),
}

PUPPET_POSE_CREATES = {
    "tactile_hand_feel": ["action_if_absent"],
    "puppet_body_pose": ["action_if_absent"],
}

PUPPET_POSE_NOTES = {
    "tactile_hand_feel": (
        "tactile_hand_feel: real-time surface-sensing finger contour drape and grasp on an ARMATURE target. "
        "Optionally reaches target_wrist_world via full-body IK, auto-senses nearby scene meshes within "
        "auto_sense_radius_m (or explicit props), supports multi-mesh characters, and conforms each phalanx "
        "segment to arbitrary contours (SURFACE_DRAPE, POWER_GRASP, PINCH_GRASP, RESOLVE, RELEASE) with zero clipping."
    ),
    "puppet_body_pose": (
        "puppet_body_pose: full-body interactive puppet solver on an ARMATURE target's FK/control bones. "
        "Supports up to 16 constraint slots (POSITION, ROTATION with optional target_euler_deg, LOOK_AT, FREEZE, LOCK), "
        "body self-collision avoidance, automatic foot contact (AUTO/FLAT/TOE_PIVOT/HEEL_PIVOT) & floor collision, "
        "ground fitting, Plant Feet Between Keys (explicit [frame_start, frame_end] up to 250 frames, or defaults to "
        "[scene.frame_start, min(scene.frame_end, scene.frame_start + 24)] when omitted), bilateral Mirror Paste, "
        "Breakdown/Push/Relax/Blend-to-Neighbor tweening, and optional pose label tagging."
    ),
}


def canonical_puppet_body_pose(result, _raw):
    params = result["parameters"]
    validate_constraint_slots(params.get("constraints"))
    fs, fe = params.get("frame_start"), params.get("frame_end")
    if (fs is None) != (fe is None):
        raise ValueError("puppet_body_pose requires both frame_start and frame_end when planting across frames")
    if fs is not None and fe is not None:
        if fe < fs:
            raise ValueError("puppet_body_pose frame_end must be >= frame_start")
        if (fe - fs + 1) > MAX_PLANT_FRAMES:
            raise ValueError("puppet_body_pose spans more than %d frames" % MAX_PLANT_FRAMES)


def puppet_pose_spec_rules():
    return {"puppet_body_pose": canonical_puppet_body_pose}


def puppet_pose_references(operation):
    if operation.get("kind") != "tactile_hand_feel":
        return []
    params = operation.get("parameters") or {}
    refs = list(params.get("props") or ())
    if params.get("mesh") is not None:
        refs.append(params["mesh"])
    return refs


def puppet_pose_work_counts(_kind, _params, base_counts):
    v, e, f = base_counts
    return v, e, f
