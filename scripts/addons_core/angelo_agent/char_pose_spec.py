# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed contract for Angelo v3.3.0 Pose Support Lock & Contact-Preserving Transfer (NO_NUMPY_OK)."""

from .action_schema_types import (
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

POSE_SUPPORT_OPS = ("SUPPORT_LOCK", "TRANSFER_POSE", "POSE_OVERLAP_AUDIT")
SUPPORT_CONTACT_REGIONS = ("AUTO_LOWEST", "FEET", "HANDS", "HIPS", "ALL")

CHAR_POSE_SUPPORT_SCHEMA = obj({
    "operation": enum(POSE_SUPPORT_OPS, "SUPPORT_LOCK"),
    "armature": NULLABLE_POINTER,
    "source_armature": NULLABLE_POINTER,
    "plane_normal": array(number(-1.0, 1.0), 3, 3, [0.0, 0.0, 1.0]),
    "plane_offset": number(-1e4, 1e4, 0.0),
    "contact_region": enum(SUPPORT_CONTACT_REGIONS, "AUTO_LOWEST"),
    "preserve_bone_lengths": boolean(True),
    "max_iterations": integer(1, 24, 10),
    "tolerance_mm": number(0.05, 10.0, 0.5),
    "contact_bones": nullable(array(text(64), 1, 16)),
}, required=("operation",))

CHAR_POSE_SCHEMAS = {"char_pose_support": CHAR_POSE_SUPPORT_SCHEMA}
CHAR_POSE_SCENE_KINDS = frozenset()
CHAR_POSE_CREATE_KINDS = frozenset()
CHAR_POSE_GEOMETRY_KEEPS = frozenset({"char_pose_support"})
CHAR_POSE_MUTATIONS = {"char_pose_support": ("object", "transforms", "armature", "pose")}
CHAR_POSE_NOTES = {
    "char_pose_support": (
        "Damped least-squares support-plane skin contact lock (zero bone stretch), contact-preserving "
        "static pose transfer across rigs, and evaluated-mesh digit/nail overlap audit."
    ),
}


def char_pose_spec_rules():
    def _check_pose(result, _raw=None):
        p = result["parameters"]
        n = p.get("plane_normal") or [0.0, 0.0, 1.0]
        if (float(n[0]) ** 2 + float(n[1]) ** 2 + float(n[2]) ** 2) < 1e-6:
            raise ValueError("char_pose_support requires non-zero plane_normal")
        if p["operation"] == "TRANSFER_POSE" and not p.get("source_armature"):
            raise ValueError("char_pose_support TRANSFER_POSE requires source_armature")
        return result

    return {"char_pose_support": _check_pose}


def char_pose_references(operation):
    p = operation.get("parameters") or {}
    return [p[k] for k in ("armature", "source_armature") if isinstance(p.get(k), str) and p[k]]


def char_pose_written_extra(operation):
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "SUPPORT_LOCK").upper()
    if op == "POSE_OVERLAP_AUDIT":
        return []
    arm = p.get("armature")
    return [arm] if isinstance(arm, str) and arm else []
