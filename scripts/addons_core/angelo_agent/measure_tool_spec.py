# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed, read-only ``angelo_measure`` geometry measurement contract (NO_NUMPY_OK).

Provides batched evaluated 3D geometry measurements (bounds, dimensions, pairwise
distance, gap/overlap, all-pairs overlap, contact, raycast, manifoldness, surface
area, signed volume, clearance, UV audit) with optional temporal frame_range
sampling, numeric assertions, and significant-digit float rounding.
"""

import math
import re

from .handles_v2 import DEFAULT_SIG_FIGS, MAX_SIG_FIGS, MIN_SIG_FIGS, normalize_precision
from . import headless_read_helpers as _read_helpers, read_only
from .scene_spec import HANDLE, HANDLE_PATTERN, MAX_OBJECT_BATCH

MAX_MEASUREMENTS = 16
MAX_ALL_PAIRS_OBJECTS = 64
MAX_ALL_PAIRS_LIMIT = 256
DEFAULT_MAX_PAIRS = 128
MAX_FRAME_RANGE_SAMPLES = 120
MIN_FRAME = -10000
MAX_FRAME = 100000
MIN_TEXEL_RES = 64
MAX_TEXEL_RES = 8192
DEFAULT_TEXEL_RES = 1024
DEFAULT_PRECISION = DEFAULT_SIG_FIGS
DEFAULT_MAX_DISTANCE = 1000.0
DEFAULT_TOLERANCE = 1e-4
MAX_COORD = 1e6
MAX_DISTANCE_LIMIT = 1e6
MAX_TOLERANCE = 100.0

MEASURE_KINDS = (
    "BOUNDS",
    "DIMENSIONS",
    "DISTANCE",
    "GAP_OVERLAP",
    "CONTACT",
    "RAY_CAST",
    "MANIFOLD",
    "AREA",
    "VOLUME",
    "CLEARANCE",
    "ALL_PAIRS_OVERLAP",
    "UV_AUDIT",
    "TRAVERSAL",
)
ASSERT_OPS = ("LT", "LE", "EQ", "GE", "GT")
_ASSERT_OP_ALIASES = {"<": "LT", "<=": "LE", "==": "EQ", ">=": "GE", ">": "GT"}
SPACES = ("WORLD", "LOCAL")
PRECISION_MODES = ("COMPACT", "FULL")

_VEC3 = {
    "type": "array",
    "items": {"type": "number", "minimum": -MAX_COORD, "maximum": MAX_COORD},
    "minItems": 3,
    "maxItems": 3,
}

_FRAME_RANGE_SCHEMA = {
    "type": "object",
    "properties": {
        "start": {"type": "integer", "minimum": MIN_FRAME, "maximum": MAX_FRAME},
        "end": {"type": "integer", "minimum": MIN_FRAME, "maximum": MAX_FRAME},
        "step": {"type": "integer", "minimum": 1, "maximum": MAX_FRAME - MIN_FRAME, "default": 1},
    },
    "required": ["start", "end"],
    "additionalProperties": False,
}

_MEASUREMENT_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "minLength": 1, "maxLength": 64},
        "kind": {"type": "string", "enum": list(MEASURE_KINDS)},
        "target": dict(HANDLE),
        "target_b": dict(HANDLE),
        "targets": {
            "type": "array",
            "items": dict(HANDLE),
            "minItems": 1,
            "maxItems": MAX_ALL_PAIRS_OBJECTS,
            "uniqueItems": True,
        },
        "origin": dict(_VEC3),
        "destination": {"type": "array", "items": {"type": "number"}},
        "direction": dict(_VEC3),
        "player_profile": {"type": "string"},
        "sprinting": {"type": "boolean"},
        "max_distance": {"type": "number", "minimum": 1e-6, "maximum": MAX_DISTANCE_LIMIT, "default": DEFAULT_MAX_DISTANCE},
        "space": {"type": "string", "enum": list(SPACES), "default": "WORLD"},
        "evaluated": {"type": "boolean", "default": True},
        "tolerance": {"type": "number", "minimum": 0.0, "maximum": MAX_TOLERANCE},
        "ground_z": {"type": "number", "minimum": -MAX_COORD, "maximum": MAX_COORD},
        "max_pairs": {"type": "integer", "minimum": 1, "maximum": MAX_ALL_PAIRS_LIMIT, "default": DEFAULT_MAX_PAIRS},
        "frame_range": _FRAME_RANGE_SCHEMA,
        "uv_map": {"type": "string", "minLength": 1, "maxLength": 64},
        "texel_resolution": {"type": "integer", "minimum": MIN_TEXEL_RES, "maximum": MAX_TEXEL_RES, "default": DEFAULT_TEXEL_RES},
        "assert_op": {"type": "string", "enum": list(ASSERT_OPS)},
        "assert_value": {"type": "number", "minimum": -1e12, "maximum": 1e12},
        "assert_tolerance": {"type": "number", "minimum": 0.0, "maximum": MAX_TOLERANCE},
    },
    "required": ["kind"],
    "additionalProperties": False,
}

_PRECISION_SCHEMA = {
    "oneOf": [
        {"type": "integer", "minimum": MIN_SIG_FIGS, "maximum": MAX_SIG_FIGS},
        {"type": "string", "enum": ["FULL"]},
    ],
    "default": DEFAULT_PRECISION,
}

MEASURE_TOOLS = [
    {
        "name": "angelo_measure",
        "description": (
            "Compute 1-16 read-only evaluated 3D geometry measurements on observed handles: "
            "BOUNDS, DIMENSIONS, DISTANCE, GAP_OVERLAP, CONTACT, RAY_CAST, MANIFOLD, AREA, VOLUME, "
            "CLEARANCE, ALL_PAIRS_OVERLAP, UV_AUDIT, TRAVERSAL. Separates BBOX vs MESH_BVH methods; supports "
            "optional frame_range sampling, assert_op/assert_value checks, and precision rounding."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "measurements": {
                    "type": "array",
                    "items": _MEASUREMENT_ITEM_SCHEMA,
                    "minItems": 1,
                    "maxItems": MAX_MEASUREMENTS,
                },
                "precision": _PRECISION_SCHEMA,
                "precision_mode": {"type": "string", "enum": list(PRECISION_MODES)},
            },
            "required": ["measurements"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    }
]

MEASURE_NAMES = frozenset(tool["name"] for tool in MEASURE_TOOLS)
MEASURE_SCHEMAS = read_only.frozen({tool["name"]: tool["inputSchema"] for tool in MEASURE_TOOLS})

_ITEM_FIELDS = frozenset(_MEASUREMENT_ITEM_SCHEMA["properties"])
_SINGLE_OR_MULTI = frozenset({"BOUNDS", "DIMENSIONS"})
_SINGLE_ONLY = frozenset({"MANIFOLD", "AREA", "VOLUME", "UV_AUDIT"})
_PAIR_KINDS = frozenset({"GAP_OVERLAP", "CLEARANCE"})
_FRAME_RANGE_FIELDS = frozenset({"start", "end", "step"})


def _printable_id(value, label):
    if (
        type(value) is not str
        or not 1 <= len(value) <= 64
        or not value.strip()
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ValueError("%s requires 1-64 printable characters" % label)
    return value


def _finite_number(value, low, high, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("%s requires a finite number from %g to %g" % (label, low, high))
    return float(value)


def _vec3(value, label, *, nonzero=False):
    if type(value) is not list or len(value) != 3:
        raise ValueError("%s requires a 3-element numeric vector" % label)
    out = [_finite_number(v, -MAX_COORD, MAX_COORD, "%s[%d]" % (label, i)) for i, v in enumerate(value)]
    if nonzero and math.sqrt(out[0] * out[0] + out[1] * out[1] + out[2] * out[2]) <= 1e-12:
        raise ValueError("%s must be a non-zero 3D vector" % label)
    return out


def _bounded_int(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("%s requires an integer from %d to %d" % (label, low, high))
    return value


def _validate_frame_range(value, label):
    if type(value) is not dict:
        raise ValueError("%s must be an object with start, end, and optional step" % label)
    extra = set(value) - _FRAME_RANGE_FIELDS
    if extra or "start" not in value or "end" not in value:
        raise ValueError("%s requires start and end (optional step)" % label)
    start = _bounded_int(value["start"], MIN_FRAME, MAX_FRAME, label + ".start")
    end = _bounded_int(value["end"], MIN_FRAME, MAX_FRAME, label + ".end")
    if end < start:
        raise ValueError("%s.end must be >= start" % label)
    step = _bounded_int(value.get("step", 1), 1, MAX_FRAME - MIN_FRAME, label + ".step")
    if ((end - start) // step) + 1 > MAX_FRAME_RANGE_SAMPLES:
        raise ValueError("%s samples at most %d frames" % (label, MAX_FRAME_RANGE_SAMPLES))
    return {"start": start, "end": end, "step": step}


def _handle(value, label):
    return _read_helpers.validate_read_target(value, label)


def _validate_item(item, index):
    prefix = "measurements[%d]" % index
    if type(item) is not dict:
        raise ValueError("%s must be an object" % prefix)
    unknown = set(item) - _ITEM_FIELDS
    if unknown:
        raise ValueError("%s has unexpected fields: %s" % (prefix, ", ".join(sorted(unknown))))
    kind = _read_helpers.normalize_measure_kind(item.get("kind"), MEASURE_KINDS, prefix)

    out = {"kind": kind}
    if "id" in item:
        out["id"] = _printable_id(item["id"], prefix + ".id")

    space = item.get("space", "WORLD")
    if type(space) is not str or space not in SPACES:
        raise ValueError("%s.space must be WORLD or LOCAL" % prefix)
    out["space"] = space

    evaluated = item.get("evaluated", True)
    if type(evaluated) is not bool:
        raise ValueError("%s.evaluated must be boolean" % prefix)
    out["evaluated"] = evaluated

    if "target" in item:
        out["target"] = _handle(item["target"], prefix + ".target")
    if "target_b" in item:
        out["target_b"] = _handle(item["target_b"], prefix + ".target_b")
    if "targets" in item:
        targets = item["targets"]
        max_t = MAX_ALL_PAIRS_OBJECTS if kind == "ALL_PAIRS_OVERLAP" else MAX_OBJECT_BATCH
        if type(targets) is not list or not 1 <= len(targets) <= max_t:
            raise ValueError("%s.targets requires 1-%d handles" % (prefix, max_t))
        out["targets"] = [_handle(h, "%s.targets[%d]" % (prefix, i)) for i, h in enumerate(targets)]
        if len(set(out["targets"])) != len(out["targets"]):
            raise ValueError("%s.targets requires distinct handles" % prefix)

    if "origin" in item:
        out["origin"] = _vec3(item["origin"], prefix + ".origin")
    if "destination" in item:
        out["destination"] = _vec3(item["destination"], prefix + ".destination")
    if "direction" in item:
        out["direction"] = _vec3(item["direction"], prefix + ".direction", nonzero=True)
    if "player_profile" in item:
        pp = str(item["player_profile"]).upper()
        if pp not in ("FPS_STANDARD", "THIRD_PERSON", "PLATFORMER", "CUSTOM"):
            raise ValueError("%s.player_profile invalid" % prefix)
        out["player_profile"] = pp
    if "sprinting" in item:
        if type(item["sprinting"]) is not bool:
            raise ValueError("%s.sprinting must be boolean" % prefix)
        out["sprinting"] = item["sprinting"]
    if "max_distance" in item:
        out["max_distance"] = _finite_number(item["max_distance"], 1e-6, MAX_DISTANCE_LIMIT, prefix + ".max_distance")
    if "tolerance" in item:
        out["tolerance"] = _finite_number(item["tolerance"], 0.0, MAX_TOLERANCE, prefix + ".tolerance")
    if "assert_tolerance" in item:
        out["assert_tolerance"] = _finite_number(item["assert_tolerance"], 0.0, MAX_TOLERANCE, prefix + ".assert_tolerance")
    if "ground_z" in item:
        out["ground_z"] = _finite_number(item["ground_z"], -MAX_COORD, MAX_COORD, prefix + ".ground_z")
    if "max_pairs" in item:
        out["max_pairs"] = _bounded_int(item["max_pairs"], 1, MAX_ALL_PAIRS_LIMIT, prefix + ".max_pairs")
    if "frame_range" in item:
        out["frame_range"] = _validate_frame_range(item["frame_range"], prefix + ".frame_range")
    if "uv_map" in item:
        out["uv_map"] = _printable_id(item["uv_map"], prefix + ".uv_map")
    if "texel_resolution" in item:
        out["texel_resolution"] = _bounded_int(item["texel_resolution"], MIN_TEXEL_RES, MAX_TEXEL_RES, prefix + ".texel_resolution")

    has_op, has_val = "assert_op" in item, "assert_value" in item
    if has_op != has_val:
        raise ValueError("%s requires both assert_op and assert_value together" % prefix)
    if has_op:
        op = item["assert_op"]
        if type(op) is str:
            op = _ASSERT_OP_ALIASES.get(op, op)
        if type(op) is not str or op not in ASSERT_OPS:
            raise ValueError("%s.assert_op must be one of: %s" % (prefix, ", ".join(ASSERT_OPS)))
        out["assert_op"] = op
        out["assert_value"] = _finite_number(item["assert_value"], -1e12, 1e12, prefix + ".assert_value")

    if kind in _SINGLE_ONLY:
        if "target" not in out or "target_b" in out or "targets" in out:
            raise ValueError("%s (%s) requires exactly target" % (prefix, kind))
    elif kind in _SINGLE_OR_MULTI:
        if ("target" in out) == ("targets" in out) or "target_b" in out:
            raise ValueError("%s (%s) requires target or targets (not both)" % (prefix, kind))
    elif kind in _PAIR_KINDS:
        has_pair = "target" in out and "target_b" in out and "targets" not in out
        has_multi = "targets" in out and len(out["targets"]) >= 2 and "target" not in out and "target_b" not in out
        if not (has_pair or has_multi):
            raise ValueError("%s (%s) requires (target and target_b) or targets (2+ handles)" % (prefix, kind))
        if has_pair and out["target"] == out["target_b"]:
            raise ValueError("%s (%s) requires two distinct object handles" % (prefix, kind))
    elif kind == "DISTANCE":
        has_pair = "target" in out and "target_b" in out and "targets" not in out
        has_point = "target" in out and "origin" in out and "target_b" not in out and "targets" not in out
        has_multi = "targets" in out and len(out["targets"]) >= 2 and "target" not in out and "target_b" not in out
        if not (has_pair or has_point or has_multi):
            raise ValueError("%s (DISTANCE) requires (target + target_b), (target + origin), or targets (2+)" % prefix)
    elif kind == "CONTACT":
        if "target" not in out or "targets" in out:
            raise ValueError("%s (CONTACT) requires target (and optional target_b or ground_z)" % prefix)
        if "target_b" in out and out["target"] == out["target_b"]:
            raise ValueError("%s (CONTACT) target and target_b must be distinct" % prefix)
    elif kind == "RAY_CAST":
        if "origin" not in out or "direction" not in out:
            raise ValueError("%s (RAY_CAST) requires origin and non-zero direction" % prefix)
        if "target" in out and "targets" in out:
            raise ValueError("%s (RAY_CAST) takes target or targets, not both" % prefix)
        out.setdefault("max_distance", DEFAULT_MAX_DISTANCE)
    elif kind == "ALL_PAIRS_OVERLAP":
        if "target" in out or "target_b" in out:
            raise ValueError("%s (ALL_PAIRS_OVERLAP) takes optional targets (2-%d handles), not target/target_b" % (prefix, MAX_ALL_PAIRS_OBJECTS))
        if "targets" in out and len(out["targets"]) < 2:
            raise ValueError("%s (ALL_PAIRS_OVERLAP) targets requires at least 2 handles" % prefix)
        out.setdefault("max_pairs", DEFAULT_MAX_PAIRS)
    if kind == "UV_AUDIT":
        out.setdefault("texel_resolution", DEFAULT_TEXEL_RES)
    elif kind == "TRAVERSAL":
        has_pts = "origin" in out and "destination" in out
        has_objs = "target" in out and "target_b" in out
        if not (has_pts or has_objs):
            raise ValueError("%s (TRAVERSAL) requires (origin + destination) or (target + target_b)" % prefix)

    if space == "LOCAL" and (
        kind in ("GAP_OVERLAP", "CLEARANCE", "RAY_CAST", "ALL_PAIRS_OVERLAP")
        or (kind == "DISTANCE" and ("target_b" in out or "targets" in out))
        or (kind == "CONTACT" and "target_b" in out)
    ):
        raise ValueError(
            "%s (%s) does not support space='LOCAL' because local spaces are incomparable across objects; use space='WORLD'"
            % (prefix, kind)
        )

    out.setdefault("tolerance", DEFAULT_TOLERANCE)
    return out


def validate_measure(name, args):
    """Validate an ``angelo_measure`` call standalone without touching Blender."""
    if type(name) is not str or name not in MEASURE_NAMES or type(args) is not dict:
        raise ValueError("Unknown measurement tool or non-object arguments")
    schema = MEASURE_SCHEMAS[name]
    if set(args) - set(schema["properties"]) or set(schema["required"]) - set(args):
        raise ValueError("Unexpected or missing angelo_measure argument")
    items = args["measurements"]
    if type(items) is not list or not 1 <= len(items) <= MAX_MEASUREMENTS:
        raise ValueError("measurements requires a list of 1-%d items" % MAX_MEASUREMENTS)
    precision = normalize_precision(args.get("precision", DEFAULT_PRECISION), args.get("precision_mode"))
    normalized = []
    seen_ids = set()
    for index, item in enumerate(items):
        checked = _validate_item(item, index)
        mid = checked.get("id")
        if mid is not None:
            if mid in seen_ids:
                raise ValueError("Duplicate measurement id %r" % mid)
            seen_ids.add(mid)
        normalized.append(checked)
    return {
        "measurements": normalized,
        "precision": precision,
        "precision_mode": "FULL" if precision == "FULL" else "COMPACT",
    }
