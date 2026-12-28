# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Rigging, Skinning & Animation domain action specs (NO_NUMPY_OK).

Defines 7 missing native domain action kinds:
- ``bone_constraint_manage``: ADD/CONFIGURE/REMOVE/MOVE PoseBone constraints (all 29 types)
- ``ik_setup``: high-level IK chain setup with optional control empties/bones
- ``bones_from_data``: declarative armature bone construction (<= 500 bones) + symmetrize
- ``skin_bind``: AUTO/ENVELOPE/EMPTY_GROUPS/NEAREST_BONE/VOXEL_HEAT/VERTEX + diagnostics
- ``weights_op``: NORMALIZE_ALL/LIMIT_TOTAL/CLEAN/SMOOTH/MIRROR/LEVELS/QUANTIZE/ASSIGN_BY_SELECTOR/TRANSFER
- ``driver_set``: safe structured drivers restricted to Blender's built-in simple-expression evaluator
- ``keyframes_set``: bulk TABLE, =expr sampled, POSE_KEY, and FMODIFIER_ADD (Blender 5.3 channelbag aware)
"""

import ast
import keyword
import math
import re

from .action_schema_types import (
    HANDLE, array, boolean, enum, integer, nullable, number, obj, text, vector,
)
from .action_selectors_v2 import VERTEX_SELECTOR_INNER, validate_vertex_selector
from .generic_settings import DENIED_CONSTRAINTS, screen_settings
from .safe_math_ast import SafeMathError, compile_expr

# All 29 Blender 5.3.1 constraint types (verified from bpy.types.Constraint.bl_rna).
ALL_CONSTRAINT_TYPES = (
    "CAMERA_SOLVER", "FOLLOW_TRACK", "OBJECT_SOLVER",
    "COPY_LOCATION", "COPY_ROTATION", "COPY_SCALE", "COPY_TRANSFORMS",
    "LIMIT_DISTANCE", "LIMIT_LOCATION", "LIMIT_ROTATION", "LIMIT_SCALE",
    "MAINTAIN_VOLUME", "TRANSFORM", "TRANSFORM_CACHE",
    "CLAMP_TO", "DAMPED_TRACK", "IK", "LOCKED_TRACK", "SPLINE_IK", "STRETCH_TO", "TRACK_TO",
    "ACTION", "ARMATURE", "CHILD_OF", "FLOOR", "FOLLOW_PATH", "GEOMETRY_ATTRIBUTE", "PIVOT", "SHRINKWRAP",
)
BONE_CONSTRAINT_OPS = ("ADD", "CONFIGURE", "REMOVE", "MOVE")
SKIN_BIND_METHODS = ("AUTO", "ENVELOPE", "EMPTY_GROUPS", "NEAREST_BONE", "VOXEL_HEAT", "VERTEX")
WEIGHTS_OPS = (
    "NORMALIZE_ALL", "LIMIT_TOTAL", "CLEAN", "SMOOTH", "MIRROR",
    "LEVELS", "QUANTIZE", "ASSIGN_BY_SELECTOR", "TRANSFER",
)
DRIVER_OPS = ("SET", "REMOVE", "DELETE_INVALID")
DRIVER_TYPES = ("AVERAGE", "SUM", "MIN", "MAX", "SCRIPTED")
DRIVER_VAR_TYPES = ("SINGLE_PROP", "TRANSFORMS", "ROTATION_DIFF", "LOC_DIFF")
DRIVER_TRANSFORM_TYPES = (
    "LOC_X", "LOC_Y", "LOC_Z", "ROT_X", "ROT_Y", "ROT_Z", "ROT_W",
    "SCALE_X", "SCALE_Y", "SCALE_Z", "SCALE_AVG",
)
DRIVER_SPACES = ("WORLD_SPACE", "TRANSFORM_SPACE", "LOCAL_SPACE")
KEYFRAME_MODES = ("TABLE", "EXPR", "POSE_KEY", "FMODIFIER_ADD")
INTERP_TYPES = ("CONSTANT", "LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "QUART", "QUINT", "EXPO", "CIRC", "BACK", "BOUNCE", "ELASTIC")
EASING_TYPES = ("AUTO", "EASE_IN", "EASE_OUT", "EASE_IN_OUT")
FMODIFIER_TYPES = ("NOISE", "CYCLES", "LIMITS", "GENERATOR", "STEPPED")
ARMATURE_DISPLAY_TYPES = ("OCTAHEDRAL", "STICK", "BBONE", "ENVELOPE", "WIRE")
MAX_BONES_DATA = 500
MAX_KEYFRAME_ROWS = 2048

# Exact function allowlist accepted by Blender's C simple-expression driver evaluator
# (source/blender/blenlib/intern/expr_pylike_eval.cc:414-442 + parser min/max) so Python auto-run stays OFF.
SIMPLE_DRIVER_FUNCS = frozenset({
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
    "sqrt", "abs", "fabs", "floor", "ceil", "trunc", "round", "int",
    "min", "max", "clamp", "lerp", "smoothstep",
    "pow", "exp", "log", "fmod", "radians", "degrees",
})
_VAR_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,31}$")
_SETTING_SCALAR = {"oneOf": [{"type": "boolean"}, {"type": "number", "minimum": -1e9, "maximum": 1e9}, {"type": "string", "minLength": 0, "maxLength": 512}]}
_SETTING_PTR = obj({"object": text(128)}, required=("object",))
_SETTING_VAL = {"oneOf": [_SETTING_SCALAR, {"type": "array", "items": _SETTING_SCALAR, "minItems": 0, "maxItems": 32}, _SETTING_PTR, {"type": "null"}]}
_OPEN_SETTINGS = {"type": "object", "properties": {}, "additionalProperties": _SETTING_VAL, "maxProperties": 32, "default": {}}

BONE_CONSTRAINT_MANAGE_SCHEMA = obj({
    "operation": enum(BONE_CONSTRAINT_OPS, "ADD"),
    "bone": text(64),
    "constraint_type": nullable(enum(ALL_CONSTRAINT_TYPES)),
    "name": nullable(text(64)),
    "target_object": nullable(HANDLE),
    "subtarget": nullable(text(64)),
    "influence": nullable(number(0.0, 1.0)),
    "move_to_index": nullable(integer(0, 63)),
    "settings": _OPEN_SETTINGS,
}, required=("operation", "bone"))

IK_SETUP_SCHEMA = obj({
    "tip_bone": text(64),
    "chain_length": integer(1, 64, 2),
    "target": nullable(HANDLE),
    "target_subtarget": nullable(text(64)),
    "pole": nullable(HANDLE),
    "pole_subtarget": nullable(text(64)),
    "pole_angle_deg": number(-360.0, 360.0, 0.0),
    "iterations": integer(1, 1000, 500),
    "use_tail": boolean(True),
    "use_stretch": boolean(True),
    "create_controls": boolean(False),
    "control_prefix": text(32, default="IK"),
}, required=("tip_bone",))

_BONE_DEF = obj({
    "name": text(64),
    "head": vector(),
    "tail": vector(),
    "roll": number(-2.0 * math.pi, 2.0 * math.pi, 0.0),
    "parent": nullable(text(64)),
    "connect": boolean(False),
    "deform": boolean(True),
    "bbone_segments": integer(1, 32, 1),
}, required=("name", "head", "tail"))

BONES_FROM_DATA_SCHEMA = obj({
    "bones": array(_BONE_DEF, 1, MAX_BONES_DATA),
    "clear_existing": boolean(False),
    "symmetrize": boolean(False),
    "display_type": nullable(enum(ARMATURE_DISPLAY_TYPES)),
}, required=("bones",))

SKIN_BIND_SCHEMA = obj({
    "armature": HANDLE,
    "method": enum(SKIN_BIND_METHODS, "AUTO"),
    "max_influences": integer(1, 8, 4),
    "falloff": number(0.5, 12.0, 4.0),
    "add_modifier": boolean(True),
    "normalize": boolean(True),
    "voxel_resolution": integer(8, 64, 24),
}, required=("armature",))

WEIGHTS_OP_SCHEMA = obj({
    "operation": enum(WEIGHTS_OPS, "NORMALIZE_ALL"),
    "group": nullable(text(64)),
    "source_object": nullable(HANDLE),
    "selector": nullable(VERTEX_SELECTOR_INNER),
    "weight": number(0.0, 1.0, 1.0),
    "limit": integer(1, 16, 4),
    "threshold": number(0.0, 1.0, 0.01),
    "iterations": integer(1, 50, 1),
    "factor": number(0.0, 1.0, 0.5),
    "gain": number(0.0, 10.0, 1.0),
    "offset": number(-1.0, 1.0, 0.0),
    "steps": integer(1, 64, 4),
    "mirror_topology": boolean(False),
    "lock_active": boolean(False),
}, required=("operation",))

_DRIVER_VAR = obj({
    "name": text(32, pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,31}$"),
    "type": enum(DRIVER_VAR_TYPES, "TRANSFORMS"),
    "target": HANDLE,
    "data_path": nullable(text(128)),
    "bone_target": nullable(text(64)),
    "transform_type": enum(DRIVER_TRANSFORM_TYPES, "LOC_X"),
    "transform_space": enum(DRIVER_SPACES, "WORLD_SPACE"),
    "target2": nullable(HANDLE),
    "bone_target2": nullable(text(64)),
}, required=("name", "target"))

_CLAMP_BOUND = {"oneOf": [number(-1e6, 1e6), {"type": "null"}]}
DRIVER_SET_SCHEMA = obj({
    "operation": enum(DRIVER_OPS, "SET"),
    "driver_type": nullable(enum(DRIVER_TYPES)),
    "data_path": nullable(text(128)),
    "index": integer(-1, 3, -1),
    "bone": nullable(text(64)),
    "expression": nullable(text(255)),
    "scale": nullable(number(-1e6, 1e6)),
    "offset": nullable(number(-1e6, 1e6)),
    "clamp": nullable(array(_CLAMP_BOUND, 2, 2)),
    "variables": array(_DRIVER_VAR, 0, 16, []),
}, required=("operation",))

_KEY_ROW = {"type": "array", "minItems": 2, "maxItems": 4, "items": {"oneOf": [
    {"type": "number", "minimum": -1e6, "maximum": 1e6},
    {"type": "string", "minLength": 1, "maxLength": 32},
]}}
_POSE_KEY_ITEM = obj({
    "bone": text(64),
    "frame": number(-10000, 100000),
    "location": nullable(vector()),
    "rotation": nullable(vector(limit=2 * math.pi)),
    "scale": nullable(vector(limit=1000)),
    "channels": array(enum(("LOCATION", "ROTATION_EULER", "ROTATION_QUATERNION", "SCALE")), 0, 4, []),
}, required=("bone", "frame"))

KEYFRAMES_SET_SCHEMA = obj({
    "mode": enum(KEYFRAME_MODES, "TABLE"),
    "data_path": nullable(text(128)),
    "index": integer(-1, 3, -1),
    "bone": nullable(text(64)),
    "keys": array(_KEY_ROW, 0, MAX_KEYFRAME_ROWS, []),
    "expr": nullable(text(512)),
    "frame_start": integer(-10000, 100000, 1),
    "frame_end": integer(-10000, 100000, 60),
    "step": integer(1, 60, 1),
    "interpolation": enum(INTERP_TYPES, "BEZIER"),
    "easing": enum(EASING_TYPES, "AUTO"),
    "pose_bones": array(_POSE_KEY_ITEM, 0, 256, []),
    "fmodifier_type": nullable(enum(FMODIFIER_TYPES)),
    "fmodifier_settings": _OPEN_SETTINGS,
}, required=("mode",))

V330_RIG_ANIM_SCHEMAS = {
    "bone_constraint_manage": BONE_CONSTRAINT_MANAGE_SCHEMA,
    "ik_setup": IK_SETUP_SCHEMA,
    "bones_from_data": BONES_FROM_DATA_SCHEMA,
    "skin_bind": SKIN_BIND_SCHEMA,
    "weights_op": WEIGHTS_OP_SCHEMA,
    "driver_set": DRIVER_SET_SCHEMA,
    "keyframes_set": KEYFRAMES_SET_SCHEMA,
}
V330_RIG_ANIM_SCENE_KINDS = frozenset()
V330_RIG_ANIM_CREATE_KINDS = frozenset()
V330_RIG_ANIM_MUTATIONS = {
    "bone_constraint_manage": ("object", "pose", "constraints"),
    "ik_setup": ("object", "pose", "constraints"),
    "bones_from_data": ("object", "armature", "pose"),
    "skin_bind": ("object", "mesh", "modifiers", "vertex_groups"),
    "weights_op": ("object", "mesh", "vertex_groups"),
    "driver_set": ("object", "animation"),
    "keyframes_set": ("object", "animation", "pose"),
}
V330_RIG_ANIM_GEOMETRY_KEEPS = frozenset(V330_RIG_ANIM_SCHEMAS)
V330_RIG_ANIM_NOTES = {
    "bone_constraint_manage": "ADD/CONFIGURE/REMOVE/MOVE PoseBone constraints across all 29 Blender constraint types.",
    "ik_setup": "Configure PoseBone IK chain with target, pole, pole angle, iterations, and optional control empties.",
    "bones_from_data": "Declarative armature skeleton construction (<=500 bones) with parenting, connect, roll, and symmetrize.",
    "skin_bind": "Bind mesh to armature (AUTO/ENVELOPE/EMPTY_GROUPS/NEAREST_BONE/VOXEL_HEAT/VERTEX) with unweighted-vertex diagnostics.",
    "weights_op": "Vertex weight maintenance: NORMALIZE_ALL, LIMIT_TOTAL, CLEAN, SMOOTH, MIRROR, LEVELS, QUANTIZE, ASSIGN_BY_SELECTOR, TRANSFER.",
    "driver_set": "Safe structured drivers: native AVERAGE/SUM/MIN/MAX with affine scale/offset/clamp C F-modifiers, or double-gated simple SCRIPTED expressions (auto-run stays OFF).",
    "keyframes_set": "Bulk keyframe table, =expr sampled curves, multi-bone pose_key, and fmodifier_add (Blender 5.3 Action channelbag aware).",
}


def validate_simple_driver_expr(expr, var_names=()):
    """Validate that ``expr`` fits Blender's C simple-expression evaluator (zero arbitrary Python)."""
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("Driver expression must be a non-empty simple math expression")
    raw = expr.strip()
    if raw.startswith("="):
        raw = raw[1:].strip()
    if len(raw.encode("utf-8")) > 255:
        raise ValueError("Driver expression exceeds Blender's 255-character limit")
    for vn in var_names:
        if not isinstance(vn, str) or not _VAR_NAME_RE.match(vn) or vn == "self" or keyword.iskeyword(vn):
            raise ValueError(f"Invalid driver variable identifier: {vn!r}")
    allowed = set(var_names) | {"frame", "pi", "tau", "e"}
    try:
        compiled = compile_expr(raw, allowed_vars=allowed, require_prefix=False)
    except SafeMathError as exc:
        raise ValueError(f"Unsafe driver expression rejected: {exc}") from None
    for node in ast.walk(compiled.tree):
        if isinstance(node, ast.Call):
            fname = getattr(node.func, "id", "")
            if fname not in SIMPLE_DRIVER_FUNCS:
                raise ValueError(f"Driver function '{fname}' is not in Blender's simple-expression subset")
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.FloorDiv, ast.Mod)):
            raise ValueError("Driver simple-expression evaluator forbids // and %; use floor() or basic ops")
    if len(compiled.source.encode("utf-8")) > 255:
        raise ValueError("Driver expression exceeds Blender's 255-character limit")
    return compiled.source


def _canon_bone_constraint(result, raw):
    p = result["parameters"]
    op = p["operation"]
    if op == "ADD" and not p.get("constraint_type"):
        raise ValueError("bone_constraint_manage ADD requires constraint_type")
    if p.get("constraint_type") in DENIED_CONSTRAINTS:
        raise ValueError("Script constraints are denied")
    if op in ("CONFIGURE", "REMOVE", "MOVE") and not p.get("name"):
        raise ValueError(f"bone_constraint_manage {op} requires constraint name")
    if op == "MOVE" and p.get("move_to_index") is None:
        raise ValueError("bone_constraint_manage MOVE requires move_to_index")
    raw_settings = (raw.get("parameters") or {}).get("settings") or {}
    screen_settings(raw_settings)
    p["settings"] = dict(raw_settings)


def _canon_bones_from_data(result, _raw):
    bones = result["parameters"]["bones"]
    seen = set()
    for b in bones:
        if b["name"] in seen:
            raise ValueError(f"Duplicate bone name in bones_from_data: {b['name']}")
        seen.add(b["name"])
        if math.dist(b["head"], b["tail"]) <= 1e-6:
            raise ValueError(f"Bone '{b['name']}' has degenerate zero length")
        if b.get("connect") and not b.get("parent"):
            raise ValueError(f"Connected bone '{b['name']}' requires a parent")


def _canon_weights_op(result, _raw):
    p = result["parameters"]
    op = p["operation"]
    if op == "ASSIGN_BY_SELECTOR":
        if not p.get("group") or p.get("selector") is None:
            raise ValueError("weights_op ASSIGN_BY_SELECTOR requires group and selector")
        validate_vertex_selector(p["selector"])
    elif op == "TRANSFER" and not p.get("source_object"):
        raise ValueError("weights_op TRANSFER requires source_object")


def _canon_driver_set(result, _raw):
    from . import rna_rules
    p = result["parameters"]
    op = p["operation"]
    if op in ("SET", "REMOVE"):
        if not p.get("data_path"):
            raise ValueError(f"driver_set {op} requires data_path")
        rna_rules.screen_path(p["data_path"], struct=True)
    if op == "SET":
        var_names = [v["name"] for v in p.get("variables", ())]
        if len(var_names) != len(set(var_names)):
            raise ValueError("Duplicate driver variable names")
        for key in ("scale", "offset"):
            val = p.get(key)
            if val is not None and (isinstance(val, bool) or not math.isfinite(float(val)) or abs(float(val)) > 1e6):
                raise ValueError(f"driver_set {key} must be a finite number in [-1e6, 1e6]")
        clamp = p.get("clamp")
        if clamp is not None:
            if not isinstance(clamp, (list, tuple)) or len(clamp) != 2:
                raise ValueError("driver_set clamp must be a 2-element [min, max] array")
            lo, hi = clamp[0], clamp[1]
            for bound in (lo, hi):
                if bound is not None and (isinstance(bound, bool) or not math.isfinite(float(bound)) or abs(float(bound)) > 1e6):
                    raise ValueError("driver_set clamp bounds must be finite numbers in [-1e6, 1e6] or null")
            if lo is not None and hi is not None and float(lo) > float(hi):
                raise ValueError("driver_set clamp requires min <= max")
        expr = p.get("expression")
        drv_type = p.get("driver_type") or ("SCRIPTED" if expr is not None else "AVERAGE")
        if drv_type == "SCRIPTED":
            if not expr:
                raise ValueError("driver_set SCRIPTED requires a valid simple expression")
            p["expression"] = validate_simple_driver_expr(expr, var_names=var_names)
        elif expr is not None:
            raise ValueError(f"driver_set expression is only valid when driver_type is SCRIPTED (got {drv_type})")
        p["driver_type"] = drv_type
        for v in p.get("variables", ()):
            if v["type"] == "SINGLE_PROP":
                if not v.get("data_path"):
                    raise ValueError(f"SINGLE_PROP variable '{v['name']}' requires data_path")
                rna_rules.screen_path(v["data_path"], struct=True)


def _canon_keyframes_set(result, raw):
    p = result["parameters"]
    mode = p["mode"]
    if mode == "TABLE":
        if not p.get("data_path") or not p.get("keys"):
            raise ValueError("keyframes_set TABLE requires data_path and non-empty keys")
        for row in p["keys"]:
            if not isinstance(row[0], (int, float)) or not isinstance(row[1], (int, float)):
                raise ValueError("keyframes_set TABLE rows must begin with numeric [frame, value]")
            if len(row) >= 3 and row[2] not in INTERP_TYPES:
                raise ValueError(f"Invalid keyframe interpolation: {row[2]}")
            if len(row) >= 4 and row[3] not in EASING_TYPES:
                raise ValueError(f"Invalid keyframe easing: {row[3]}")
    elif mode == "EXPR":
        if not p.get("data_path") or not p.get("expr"):
            raise ValueError("keyframes_set EXPR requires data_path and expr")
        if p["frame_end"] < p["frame_start"]:
            raise ValueError("keyframes_set EXPR frame_end must be >= frame_start")
        if ((p["frame_end"] - p["frame_start"]) // p["step"]) + 1 > MAX_KEYFRAME_ROWS:
            raise ValueError(f"keyframes_set EXPR sample count exceeds {MAX_KEYFRAME_ROWS}")
        compile_expr(p["expr"], allowed_vars=("frame", "t", "i", "n", "fps"), require_prefix=True)
    elif mode == "POSE_KEY":
        if not p.get("pose_bones"):
            raise ValueError("keyframes_set POSE_KEY requires non-empty pose_bones")
    elif mode == "FMODIFIER_ADD":
        if not p.get("data_path") or not p.get("fmodifier_type"):
            raise ValueError("keyframes_set FMODIFIER_ADD requires data_path and fmodifier_type")
        raw_s = (raw.get("parameters") or {}).get("fmodifier_settings") or {}
        screen_settings(raw_s)
        p["fmodifier_settings"] = dict(raw_s)


def v330_rig_anim_spec_rules():
    return {
        "bone_constraint_manage": _canon_bone_constraint,
        "bones_from_data": _canon_bones_from_data,
        "weights_op": _canon_weights_op,
        "driver_set": _canon_driver_set,
        "keyframes_set": _canon_keyframes_set,
    }


def v330_rig_anim_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters") or {}
    refs = []
    if kind == "bone_constraint_manage" and p.get("target_object"):
        refs.append(p["target_object"])
    elif kind == "ik_setup":
        for k in ("target", "pole"):
            if p.get(k):
                refs.append(p[k])
    elif kind == "skin_bind" and p.get("armature"):
        refs.append(p["armature"])
    elif kind == "weights_op" and p.get("source_object"):
        refs.append(p["source_object"])
    elif kind == "driver_set":
        for v in p.get("variables", ()):
            for k in ("target", "target2"):
                if v.get(k):
                    refs.append(v[k])
    return refs


def v330_rig_anim_work_counts(kind, params, base_counts):
    if kind not in V330_RIG_ANIM_SCHEMAS:
        return None
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "bones_from_data":
        n = len(params.get("bones", ())) * (2 if params.get("symmetrize") else 1)
        return max(v, n * 4), max(e, n * 4), f
    return v, e, f
