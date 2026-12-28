# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schemas and canonical validators for Angelo's native shape key toolkit (pure Python, no bpy/numpy)."""

import math

from .action_schema_types import POINTER, array, boolean, enum, integer, nullable, number, obj, text
from .shape_key_presets import CATEGORIES

KINDS = frozenset({"shape_key_sync", "shape_key_cleanup", "shape_key_batch"})

_CATEGORY_LIST = dict(array(enum(CATEGORIES), 0, len(CATEGORIES), []), uniqueItems=True)
_NAME_LIST = dict(array(text(64), 0, 256, []), uniqueItems=True)
_KEY_MAP = {
    "type": "object", "properties": {}, "additionalProperties": text(64),
    "maxProperties": 256, "default": {},
}
_VALUE_MAP = {
    "type": "object", "properties": {}, "additionalProperties": number(-10, 10),
    "maxProperties": 256, "default": {},
}

SHAPE_KEY_SCHEMAS = {
    "shape_key_sync": obj({
        "action": enum(["LINK", "UNLINK", "COPY_VALUES"], "LINK"),
        "targets": dict(array(POINTER, 1, 32), uniqueItems=True),
        "match_mode": enum(["EXACT", "CASE_INSENSITIVE"], "EXACT"),
        "mapping": _KEY_MAP,
        "categories": _CATEGORY_LIST,
        "names": _NAME_LIST,
        "prefix": nullable(text(64)),
        "overwrite_drivers": boolean(False),
        "match_ranges": boolean(True),
        "keep_values": boolean(True),
        "all_drivers": boolean(False),
    }, ["targets"]),
    "shape_key_cleanup": obj({
        "remove_empty": boolean(True),
        "remove_duplicates": boolean(False),
        "remove_broken_drivers": boolean(True),
        "reset_values": boolean(False),
        "include_animated": boolean(False),
        "empty_epsilon": number(1e-7, 1e-2, 1e-5),
        "dup_epsilon": number(1e-7, 1e-2, 1e-5),
        "categories": _CATEGORY_LIST,
        "exclude_names": _NAME_LIST,
    }),
    "shape_key_batch": obj({
        "mode": enum(["SET_VALUES", "ZERO", "MUTE", "UNMUTE", "SOLO", "SORT_BY_CATEGORY"]),
        "values": _VALUE_MAP,
        "categories": _CATEGORY_LIST,
        "query": nullable(text(64)),
        "names": _NAME_LIST,
        "sync_targets": dict(array(POINTER, 0, 32, []), uniqueItems=True),
        "frame": nullable(integer(-10000, 100000)),
    }, ["mode"]),
}

SHAPE_KEY_MUTATIONS = {
    "shape_key_sync": ("object", "mesh"),
    "shape_key_cleanup": ("object", "mesh"),
    "shape_key_batch": ("object", "mesh"),
}

SHAPE_KEY_AUDIT_CHECK = {
    "type": "object",
    "properties": {
        "kind": {"const": "shape_key_audit"},
        "target": {"type": "string", "minLength": 1, "maxLength": 128},
        "compare_targets": {"type": "array", "items": POINTER, "maxItems": 16, "uniqueItems": True},
        "empty_epsilon": {"type": "number", "minimum": 1e-7, "maximum": 1e-2},
        "dup_epsilon": {"type": "number", "minimum": 1e-7, "maximum": 1e-2},
        "max_empty": {"type": "integer", "minimum": 0, "maximum": 2048},
        "max_duplicates": {"type": "integer", "minimum": 0, "maximum": 2048},
        "max_broken_drivers": {"type": "integer", "minimum": 0, "maximum": 2048},
        "min_keys": {"type": "integer", "minimum": 0, "maximum": 2048},
        "require_synced": {"type": "boolean"},
    },
    "required": ["kind", "target"],
    "additionalProperties": False,
}


def _check_map_keys(mapping, field):
    for key in mapping:
        if type(key) is not str or not key.strip() or len(key) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in key):
            raise ValueError("%s keys must be 1..64 printable characters" % field)
        try:
            key.encode("utf-8")
        except UnicodeEncodeError as err:
            raise ValueError("%s keys must be valid UTF-8" % field) from err


def canonical(result, _raw=None):
    """Cross-field validation for shape_key_sync, shape_key_cleanup, and shape_key_batch."""
    kind, params, target = result["kind"], result["parameters"], result["target"]
    if kind == "shape_key_sync":
        if target in params["targets"]:
            raise ValueError("shape_key_sync targets must differ from the source target")
        _check_map_keys(params["mapping"], "mapping")
        if params["all_drivers"] and params["action"] != "UNLINK":
            raise ValueError("all_drivers is only valid when action is UNLINK")
    elif kind == "shape_key_cleanup":
        if not any(params[f] for f in ("remove_empty", "remove_duplicates", "remove_broken_drivers", "reset_values")):
            raise ValueError("shape_key_cleanup requires at least one cleanup action enabled")
    elif kind == "shape_key_batch":
        mode = params["mode"]
        _check_map_keys(params["values"], "values")
        for key, val in params["values"].items():
            if type(val) not in (int, float) or not math.isfinite(val):
                raise ValueError("values[%r] must be a finite number" % key)
        if mode == "SET_VALUES" and not params["values"]:
            raise ValueError("shape_key_batch SET_VALUES requires at least one entry in values")
        if mode != "SET_VALUES" and params["values"]:
            raise ValueError("shape_key_batch values is only valid for SET_VALUES mode")
        if params["frame"] is not None and mode not in ("SET_VALUES", "ZERO"):
            raise ValueError("shape_key_batch frame is only valid for SET_VALUES or ZERO mode")
        if target in params["sync_targets"]:
            raise ValueError("shape_key_batch sync_targets must differ from the target")
        if mode == "SORT_BY_CATEGORY":
            if params["sync_targets"]:
                raise ValueError("shape_key_batch sync_targets is not valid with SORT_BY_CATEGORY")
            if params["categories"] or params["query"] or params["names"]:
                raise ValueError("shape_key_batch SORT_BY_CATEGORY does not accept categories, query, or names filters")
    return result


def references(operation):
    """Extra object references (beyond operation['target']) for affected_references."""
    kind = operation["kind"]
    if kind == "shape_key_sync":
        return list(operation["parameters"]["targets"])
    if kind == "shape_key_batch":
        return list(operation["parameters"]["sync_targets"])
    return []


def written_extra(operation):
    """Extra written references (beyond target, which is omitted for shape_key_sync)."""
    kind = operation["kind"]
    if kind == "shape_key_sync":
        return list(operation["parameters"]["targets"])
    if kind == "shape_key_batch":
        return list(operation["parameters"]["sync_targets"])
    return []


def screen_audit(check):
    """Cross-field validation for the read-only shape_key_audit check."""
    targets = check.get("compare_targets") or []
    if check["target"] in targets:
        raise ValueError("shape_key_audit compare_targets must differ from target")
    if check.get("require_synced") and not targets:
        raise ValueError("shape_key_audit require_synced requires at least one compare_targets entry")


def audit_references(check):
    """Extra object references in a shape_key_audit check."""
    return list(check.get("compare_targets") or ())


def canonical_shape_key_add(result, raw):
    """Cross-field validation for ``shape_key_add`` (align omitted ``value`` clamping with ``shape_key_edit``)."""
    params = result["parameters"]
    if params["slider_min"] >= params["slider_max"]:
        raise ValueError("The shape key slider minimum must be below its maximum")
    raw_params = raw.get("parameters") if isinstance(raw.get("parameters"), dict) else {}
    if "value" not in raw_params:
        params["value"] = max(params["slider_min"], min(params["slider_max"], 0.0))
    elif not (params["slider_min"] <= params["value"] <= params["slider_max"]):
        raise ValueError("The shape key value lies outside its slider range")
