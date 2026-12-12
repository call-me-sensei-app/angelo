# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python frozen specs, schemas, and validation for Rig & Skinning Transfer (v2.5.0).

Imports NO ``bpy``, NO ``numpy``, and NO ``ui_text`` (model-facing contract) so bare system
``python3`` gates, cards, and action catalogs stay dependency-free.
"""

import math
import numbers
from types import MappingProxyType

from . import action_schema_types as _st
from .char_conform_spec import (
    LANDMARK_WEIGHT_MAX,
    LANDMARK_WEIGHT_MIN,
    MAX_CASCADE_GARMENTS,
    MAX_LANDMARK_PAIRS,
    validate_landmark_pairs,
)

RIG_TRANSFER_OPERATIONS = ("TRANSFER", "REFIT_JOINTS", "RESTORE", "INSPECT", "BUILD_STUDIO_DONOR")
RIG_TRANSFER_REGIONS = ("AUTO", "FULL_BODY", "BODY")
DRIVER_POLICIES = ("CONVERT_NATIVE", "SKIP_SCRIPTED")
RESTORE_MODES = ("FULL", "LAST_REFIT")

RIG_TRANSFER_PROP = "angelo_rig_transfer_v1"
RIG_TRANSFER_BACKUP_PROP = "angelo_rig_transfer_backup_v1"
RIG_TRANSFER_JOINTS_PROP = "angelo_rig_transfer_joints_v1"
RIG_TRANSFER_REFIT_BACKUP_PROP = "angelo_rig_transfer_refit_backup_v1"

BODY_JOINT_NAMES = (
    "HEAD_TOP",
    "NECK",
    "CHEST",
    "WAIST",
    "PELVIS",
    "SHOULDER_L",
    "ELBOW_L",
    "WRIST_L",
    "HAND_TIP_L",
    "SHOULDER_R",
    "ELBOW_R",
    "WRIST_R",
    "HAND_TIP_R",
    "HIP_L",
    "KNEE_L",
    "ANKLE_L",
    "TOE_L",
    "HIP_R",
    "KNEE_R",
    "ANKLE_R",
    "TOE_R",
)

FINGER_JOINT_NAMES = (
    "THUMB_TIP_L",
    "INDEX_TIP_L",
    "MIDDLE_TIP_L",
    "RING_TIP_L",
    "PINKY_TIP_L",
    "THUMB_TIP_R",
    "INDEX_TIP_R",
    "MIDDLE_TIP_R",
    "RING_TIP_R",
    "PINKY_TIP_R",
)

ALL_JOINT_NAMES = BODY_JOINT_NAMES + FINGER_JOINT_NAMES
JOINT_NAME_SET = frozenset(ALL_JOINT_NAMES)

JOINT_LINKS = (
    ("PELVIS", "WAIST"),
    ("WAIST", "CHEST"),
    ("CHEST", "NECK"),
    ("NECK", "HEAD_TOP"),
    ("CHEST", "SHOULDER_L"),
    ("SHOULDER_L", "ELBOW_L"),
    ("ELBOW_L", "WRIST_L"),
    ("WRIST_L", "HAND_TIP_L"),
    ("CHEST", "SHOULDER_R"),
    ("SHOULDER_R", "ELBOW_R"),
    ("ELBOW_R", "WRIST_R"),
    ("WRIST_R", "HAND_TIP_R"),
    ("PELVIS", "HIP_L"),
    ("HIP_L", "KNEE_L"),
    ("KNEE_L", "ANKLE_L"),
    ("ANKLE_L", "TOE_L"),
    ("PELVIS", "HIP_R"),
    ("HIP_R", "KNEE_R"),
    ("KNEE_R", "ANKLE_R"),
    ("ANKLE_R", "TOE_R"),
)

FINGER_LINKS = (
    ("WRIST_L", "THUMB_TIP_L"),
    ("WRIST_L", "INDEX_TIP_L"),
    ("WRIST_L", "MIDDLE_TIP_L"),
    ("WRIST_L", "RING_TIP_L"),
    ("WRIST_L", "PINKY_TIP_L"),
    ("WRIST_R", "THUMB_TIP_R"),
    ("WRIST_R", "INDEX_TIP_R"),
    ("WRIST_R", "MIDDLE_TIP_R"),
    ("WRIST_R", "RING_TIP_R"),
    ("WRIST_R", "PINKY_TIP_R"),
)

MAX_JOINT_OVERRIDES = len(ALL_JOINT_NAMES)
MAX_INFLUENCES_LIMIT = 8
MAX_TARGET_VERTS = 250_000
MAX_DONOR_VERTS = 250_000
MAX_DONOR_BONES = 600
MAX_SHAPE_KEYS = 256

STUDIO_BASE_BONES = 52
STUDIO_HELPER_BONES = 12
STUDIO_TOTAL_BONES = STUDIO_BASE_BONES + STUDIO_HELPER_BONES
STUDIO_CORRECTIVE_KEYS = 8

_JOINT_VEC_SCHEMA = _st.array(_st.number(-1000.0, 1000.0), 3, 3)

RIG_TRANSFER_SCHEMAS = MappingProxyType({
    "rig_transfer": _st.obj({
        "operation": _st.enum(RIG_TRANSFER_OPERATIONS, "TRANSFER"),
        "donor_mesh": _st.NULLABLE_POINTER,
        "donor_armature": _st.NULLABLE_POINTER,
        "use_studio_donor": _st.boolean(False),
        "region": _st.enum(RIG_TRANSFER_REGIONS, "AUTO"),
        "landmark_pairs": _st.array(
            _st.obj(
                {
                    "name": _st.text(64),
                    "source": _JOINT_VEC_SCHEMA,
                    "target": _JOINT_VEC_SCHEMA,
                    "weight": _st.number(LANDMARK_WEIGHT_MIN, LANDMARK_WEIGHT_MAX, 1.0),
                },
                ["name", "source", "target"],
            ),
            0,
            MAX_LANDMARK_PAIRS,
            [],
        ),
        "joint_overrides": _st.nullable(
            _st.obj({name: _st.nullable(_JOINT_VEC_SCHEMA) for name in ALL_JOINT_NAMES})
        ),
        "transfer_helpers": _st.boolean(True),
        "transfer_shape_keys": _st.boolean(True),
        "include_fingers": _st.boolean(True),
        "cross_section_center": _st.boolean(True),
        "symmetry_x": _st.boolean(True),
        "preserve_volume": _st.boolean(True),
        "max_influences": _st.integer(0, MAX_INFLUENCES_LIMIT, 0),
        "smooth_iters": _st.integer(0, 12, 2),
        "driver_policy": _st.enum(DRIVER_POLICIES, "CONVERT_NATIVE"),
        "reproject_weights": _st.boolean(True),
        "restore_mode": _st.enum(RESTORE_MODES, "FULL"),
        "cascade_garments": dict(_st.array(_st.POINTER, 0, MAX_CASCADE_GARMENTS, []), uniqueItems=True),
        "rig_name": _st.nullable(_st.text(64)),
        "alias": _st.ALIAS,
        "stiffness": _st.number(0.1, 5.0, 1.0),
        "iterations": _st.integer(1, 8, 4),
    }),
})

RIG_TRANSFER_KINDS = frozenset(RIG_TRANSFER_SCHEMAS)

RIG_TRANSFER_MUTATIONS = MappingProxyType({
    "rig_transfer": ("object", "mesh", "modifiers", "vertex_groups", "armature"),
})

RIG_TRANSFER_CREATES = MappingProxyType({
    "rig_transfer": ("object", "armature", "mesh"),
})

RIG_TRANSFER_NOTES = MappingProxyType({
    "rig_transfer": (
        "rig_transfer: offline deterministic target-topology-preserving rig, skinning, helper/COR bone, and "
        "corrective shape-key transfer solver (zero AI required). Wraps a disposable copy of a rigged donor "
        "mesh (or built-in Angelo Studio Donor with 52 base + 12 COR helper = 64 bones and 8 volume-preserving "
        "correctives when use_studio_donor=True) onto an unrigged target character mesh without altering target "
        "geometry, UVs, or materials. Solves in a canonical character frame (handling arbitrary yaw/+Y facing), "
        "refits donor bones via local-KNN RBF + part-masked cross-section pivot centering + 5-finger per-digit "
        "alignment + parallel-transport roll, projects weights via 3-factor confidence-masked barycentric "
        "sampling and harmonic inpainting, transfers relative_key-aware corrective shape keys + native drivers "
        "(zero SCRIPTED drivers), and optionally cascades worn garments. Use alias (e.g. 'rig') on TRANSFER "
        "or BUILD_STUDIO_DONOR to reference the created rig as '$rig' in later ops. REFIT_JOINTS and RESTORE "
        "LAST_REFIT require parameters.donor_armature (declared in write_set); REFIT_JOINTS applies nudged "
        "joint_overrides (or null entries to clear overrides) and locally advects affected weights; RESTORE "
        "FULL reverses weights, modifiers, shape keys, and RBF metadata; INSPECT is read-only; "
        "BUILD_STUDIO_DONOR generates the Studio Donor mesh and rig sized to target (read-only on target)."
    ),
})


def mirror_joint_name(name):
    """Return bilateral mirror counterpart for ``name``, or ``None`` for midline joints."""
    key = str(name or "").strip().upper()
    if key.endswith("_L"):
        cand = key[:-2] + "_R"
        return cand if cand in JOINT_NAME_SET else None
    if key.endswith("_R"):
        cand = key[:-2] + "_L"
        return cand if cand in JOINT_NAME_SET else None
    return None


def validate_joint_overrides(raw, *, allow_clear=False):
    """Validate and normalize ``joint_overrides`` mapping ``{joint_name: [x, y, z] | None}``."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("joint_overrides must be a mapping of joint names to 3D vectors")
    out = {}
    for raw_k, raw_v in raw.items():
        key = str(raw_k or "").strip().upper()
        if raw_v is None:
            if allow_clear:
                if key not in JOINT_NAME_SET:
                    raise ValueError(f"Unsupported joint_overrides key {raw_k!r}")
                out[key] = None
            continue
        if key not in JOINT_NAME_SET:
            raise ValueError(f"Unsupported joint_overrides key {raw_k!r}")
        if isinstance(raw_v, (str, bytes, dict)) or not hasattr(raw_v, "__len__"):
            raise ValueError(f"joint_overrides.{key} must be a 3-element numeric vector")
        items = list(raw_v)
        if len(items) != 3:
            raise ValueError(f"joint_overrides.{key} must be a 3-element numeric vector")
        coords = []
        for coord in items:
            if isinstance(coord, bool) or not isinstance(coord, numbers.Real):
                raise ValueError(f"joint_overrides.{key} coordinates must be numbers")
            fval = float(coord)
            if not math.isfinite(fval) or abs(fval) > 1000.0:
                raise ValueError(f"joint_overrides.{key} coordinates must be finite within [-1000, 1000]")
            coords.append(fval)
        out[key] = coords
    return out


def canonical_rig_transfer(result, _raw=None):
    """Cross-field canonical validation for ``rig_transfer`` operations."""
    params = result["parameters"]
    target = result["target"]
    op_mode = params["operation"]

    params["landmark_pairs"] = validate_landmark_pairs(params.get("landmark_pairs") or ())
    overrides = validate_joint_overrides(params.get("joint_overrides"), allow_clear=(op_mode == "REFIT_JOINTS"))
    params["joint_overrides"] = overrides if overrides else (
        {} if (op_mode == "REFIT_JOINTS" and isinstance(params.get("joint_overrides"), dict)) else None
    )

    donor_mesh = params.get("donor_mesh")
    donor_arm = params.get("donor_armature")
    if donor_mesh is not None and donor_mesh == target:
        raise ValueError("rig_transfer donor_mesh must differ from target mesh")
    if donor_arm is not None and (donor_arm == target or (donor_mesh is not None and donor_arm == donor_mesh)):
        raise ValueError("rig_transfer donor_armature must differ from target and donor_mesh")

    if op_mode == "TRANSFER":
        if bool(params.get("use_studio_donor", False)) and donor_mesh is not None:
            raise ValueError("rig_transfer TRANSFER cannot set both use_studio_donor=True and donor_mesh")
        if donor_mesh is None and not bool(params.get("use_studio_donor", False)):
            raise ValueError("rig_transfer TRANSFER requires donor_mesh or use_studio_donor=True")

    if op_mode == "REFIT_JOINTS" and donor_arm is None:
        raise ValueError("rig_transfer REFIT_JOINTS requires parameters.donor_armature (declared in write_set)")
    if op_mode == "RESTORE" and str(params.get("restore_mode", "FULL")).upper() == "LAST_REFIT" and donor_arm is None:
        raise ValueError("rig_transfer RESTORE LAST_REFIT requires parameters.donor_armature (declared in write_set)")

    if op_mode in ("INSPECT", "REFIT_JOINTS", "RESTORE") and params.get("alias") is not None:
        raise ValueError(f"rig_transfer {op_mode} does not create an object and cannot set alias")

    rig_name = params.get("rig_name")
    if rig_name is not None:
        rn = str(rig_name).strip()
        if not rn:
            raise ValueError("rig_transfer rig_name cannot be blank")
        if rn.startswith("__angelo_") or any(ord(ch) < 32 for ch in rn):
            raise ValueError("rig_transfer rig_name uses a reserved prefix or control character")

    garments = list(params.get("cascade_garments") or ())
    for ref in garments:
        if ref == target or (donor_mesh is not None and ref == donor_mesh) or (donor_arm is not None and ref == donor_arm):
            raise ValueError("rig_transfer cascade_garments must differ from target, donor_mesh, and donor_armature")


def rig_transfer_spec_rules():
    return {"rig_transfer": canonical_rig_transfer}


def rig_transfer_references(operation):
    if operation.get("kind") not in RIG_TRANSFER_KINDS:
        return []
    params = operation.get("parameters") or {}
    refs = []
    if params.get("donor_mesh") is not None:
        refs.append(params["donor_mesh"])
    if params.get("donor_armature") is not None:
        refs.append(params["donor_armature"])
    refs.extend(params.get("cascade_garments") or ())
    return list(dict.fromkeys(refs))


def rig_transfer_written_extra(operation):
    if operation.get("kind") not in RIG_TRANSFER_KINDS:
        return []
    params = operation.get("parameters") or {}
    op_mode = str(params.get("operation", "TRANSFER")).upper()
    if op_mode == "TRANSFER":
        return list(dict.fromkeys(params.get("cascade_garments") or ()))
    if op_mode == "REFIT_JOINTS" and params.get("donor_armature") is not None:
        return [params["donor_armature"]]
    if (
        op_mode == "RESTORE"
        and str(params.get("restore_mode", "FULL")).upper() == "LAST_REFIT"
        and params.get("donor_armature") is not None
    ):
        return [params["donor_armature"]]
    return []


def rig_transfer_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind not in RIG_TRANSFER_KINDS:
        return v, e, f
    op_mode = str(params.get("operation", "TRANSFER")).upper()
    if op_mode in ("INSPECT", "RESTORE"):
        return v, e, f
    iters = max(1, min(8, int(params.get("iterations", 4))))
    extra = len(params.get("cascade_garments") or ())
    mult = max(1, (2 + (iters // 2)) + extra) if op_mode == "TRANSFER" else 2
    return v * mult, e * mult, f * mult
