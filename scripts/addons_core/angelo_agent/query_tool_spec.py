# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed, read-only ``angelo_query`` batch query contract (NO_NUMPY_OK).

Consolidates scene summary, search, object detail, relationships, delta, settings,
RNA data path, .blend inspection, verification checks, assembly inspection, and
live ``NODE_TYPE`` socket introspection into one batched read-only tool (1-16 queries).
"""

import re

from .data_path import MAX_PATH_CHARS
from .handles_v2 import DEFAULT_SIG_FIGS, MAX_SIG_FIGS, MIN_SIG_FIGS, normalize_precision
from . import headless_read_helpers as _read_helpers, read_only
from .read_spec import DEFAULT_ROWS as READ_DEFAULT_ROWS, MAX_FILE_CHARS, MAX_LIST_CHARS, MAX_OFFSET, MAX_ROWS
from .scene_spec import (
    COVERAGES, CURSOR, CURSOR_PATTERN, FRAMES, HANDLE, HANDLE_PATTERN,
    MAX_FRAMES, MAX_OBJECT_BATCH, MAX_PAGE, OBJECT_TYPES, RELATION_KINDS, SECTIONS, TOKEN, TOKEN_PATTERN,
)
from .validation_spec import validate_checks

MAX_QUERIES = 16
DEFAULT_PRECISION = DEFAULT_SIG_FIGS
MAX_NODE_TYPES = 16
DEFAULT_NODE_TYPE_LIMIT = 16
MAX_NODE_TYPE_LIMIT = 64
QUERY_KINDS = (
    "SUMMARY", "SEARCH", "OBJECT", "RELATIONSHIPS", "DELTA",
    "SETTINGS", "DATA_PATH", "BLEND_FILE", "VERIFY", "ASSEMBLY", "NODE_TYPE", "SYSTEM_READINESS",
    "SLICE", "ASSERTIONS", "SCENE_DIFF",
)
READINESS_DOMAINS = ("components", "render_backends", "voice", "dictation", "mocap")
NODE_FAMILIES = ("SHADER", "GEOMETRY", "COMPOSITOR", "ALL")
PRECISION_MODES = ("COMPACT", "FULL")
DIRECTIONS = ("DEPENDENCIES", "USES", "BOTH")

_REVISION_PATTERN = r"^[a-f0-9]{64}$"
_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 64}
_LABEL_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128}
_READ_SET_ITEM = {
    "type": "object",
    "properties": {"handle": dict(HANDLE), "revision": {"type": "string", "pattern": _REVISION_PATTERN, "maxLength": 64}},
    "required": ["handle", "revision"], "additionalProperties": False,
}
_CHECK_ENVELOPE = {
    "type": "object", "properties": {"kind": {"type": "string", "minLength": 1, "maxLength": 64}},
    "required": ["kind"], "additionalProperties": True,
}

_QUERY_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "id": _ID_SCHEMA,
        "kind": {"type": "string", "enum": list(QUERY_KINDS)},
        "target": dict(HANDLE),
        "targets": {"type": "array", "items": dict(HANDLE), "minItems": 1, "maxItems": MAX_OBJECT_BATCH, "uniqueItems": True},
        "pattern": {"type": "string", "maxLength": 128},
        "object_type": {"type": "string", "enum": list(OBJECT_TYPES)},
        "types": {"type": "array", "items": {"type": "string", "enum": list(OBJECT_TYPES)}, "maxItems": len(OBJECT_TYPES), "uniqueItems": True},
        "collection": _LABEL_SCHEMA, "modifier": _LABEL_SCHEMA, "material": _LABEL_SCHEMA,
        "selected": {"type": "boolean"}, "visible": {"type": "boolean"},
        "coverage": {"type": "string", "enum": list(COVERAGES)},
        "direction": {"type": "string", "enum": list(DIRECTIONS)},
        "observation_token": dict(TOKEN), "cursor": dict(CURSOR),
        "path": {"type": "string", "minLength": 1, "maxLength": MAX_PATH_CHARS},
        "file": {"type": "string", "maxLength": MAX_FILE_CHARS},
        "list": {"type": "string", "minLength": 1, "maxLength": MAX_LIST_CHARS},
        "checks": {"type": "array", "items": _CHECK_ENVELOPE, "minItems": 1, "maxItems": 32},
        "read_set": {"type": "array", "items": _READ_SET_ITEM, "maxItems": 64},
        "fields": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 64}, "minItems": 1, "maxItems": 16, "uniqueItems": True},
        "frames": dict(FRAMES),
        "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET},
        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE},
        "depth": {"type": "integer", "minimum": 1, "maximum": 2},
        "assembly_id": _LABEL_SCHEMA,
        "node_type": _LABEL_SCHEMA,
        "node_types": {"type": "array", "items": _LABEL_SCHEMA, "minItems": 1, "maxItems": MAX_NODE_TYPES, "uniqueItems": True},
        "family": {"type": "string", "enum": list(NODE_FAMILIES)},
        "domains": {"type": "array", "items": {"type": "string", "enum": list(READINESS_DOMAINS)},
                    "minItems": 1, "maxItems": len(READINESS_DOMAINS), "uniqueItems": True},
        "verbose": {"type": "boolean"},
        "ref": {"type": "string"},
        "against": {"type": "string"},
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

QUERY_TOOLS = [{
    "name": "angelo_query",
    "description": (
        "Run 1-16 read-only scene, RNA, .blend, verify, assembly, NODE_TYPE, SYSTEM_READINESS, SLICE, ASSERTIONS, or SCENE_DIFF queries "
        "(default precision=4 sig figs; precision='FULL' raw floats) returning observed_objects handles/revisions."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "queries": {"type": "array", "items": _QUERY_ITEM_SCHEMA, "minItems": 1, "maxItems": MAX_QUERIES},
            "precision": _PRECISION_SCHEMA,
            "precision_mode": {"type": "string", "enum": list(PRECISION_MODES)},
            "detail": {"type": "string"},
            "max_bytes": {"type": "integer"},
        },
        "required": ["queries"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}]

QUERY_NAMES = frozenset(tool["name"] for tool in QUERY_TOOLS)
QUERY_SCHEMAS = read_only.frozen({tool["name"]: tool["inputSchema"] for tool in QUERY_TOOLS})

_ALLOWED_BY_KIND = {
    "SUMMARY": frozenset({"id", "kind", "object_type", "types", "collection", "offset", "limit", "fields", "verbose"}),
    "SEARCH": frozenset({"id", "kind", "pattern", "object_type", "types", "collection",
                         "modifier", "material", "selected", "visible", "coverage", "fields", "limit", "cursor", "offset", "verbose"}),
    "OBJECT": frozenset({"id", "kind", "target", "targets", "fields", "limit", "frames", "verbose"}),
    "RELATIONSHIPS": frozenset({"id", "kind", "target", "direction", "fields", "limit", "cursor", "verbose"}),
    "DELTA": frozenset({"id", "kind", "observation_token", "limit", "cursor", "verbose"}),
    "SETTINGS": frozenset({"id", "kind", "fields", "verbose"}),
    "DATA_PATH": frozenset({"id", "kind", "path", "offset", "limit", "depth", "verbose"}),
    "BLEND_FILE": frozenset({"id", "kind", "file", "list", "offset", "limit", "verbose"}),
    "VERIFY": frozenset({"id", "kind", "checks", "read_set", "verbose"}),
    "ASSEMBLY": frozenset({"id", "kind", "assembly_id", "target", "offset", "limit", "verbose"}),
    "NODE_TYPE": frozenset({"id", "kind", "node_type", "node_types", "pattern", "family", "limit", "verbose"}),
    "SYSTEM_READINESS": frozenset({"id", "kind", "domains", "verbose"}),
    "SLICE": frozenset({"id", "kind", "ref", "path", "offset", "limit", "verbose"}),
    "ASSERTIONS": frozenset({"id", "kind", "checks", "verbose"}),
    "SCENE_DIFF": frozenset({"id", "kind", "against", "verbose"}),
}
_ITEM_FIELDS = frozenset(_QUERY_ITEM_SCHEMA["properties"])


def _printable(value, maximum, label, *, allow_empty=False):
    if (type(value) is not str or len(value) > maximum or (not allow_empty and not value.strip())
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ValueError("%s requires printable text of at most %d characters" % (label, maximum))
    return value


def _whole(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("%s requires an integer from %d to %d" % (label, low, high))
    return value


def _handle(value, label):
    if type(value) is not str or re.fullmatch(HANDLE_PATTERN, value) is None:
        raise ValueError("%s requires an exact observed scene object handle" % label)
    return value


def _target_ref(value, label):
    return _read_helpers.validate_read_target(value, label)


def _choice_list(values, allowed, label, *, nonempty=True, aliases=None):
    return _read_helpers.normalize_choice_list(values, allowed, label, nonempty=nonempty, aliases=aliases)


def _validate_read_set(entries, path):
    if type(entries) is not list or len(entries) > 64:
        raise ValueError("%s requires a list of at most 64 bindings" % path)
    out, seen = [], set()
    for idx, entry in enumerate(entries):
        if type(entry) is not dict or set(entry) != {"handle", "revision"}:
            raise ValueError("%s[%d] requires exactly handle and revision" % (path, idx))
        handle = _handle(entry["handle"], "%s[%d].handle" % (path, idx))
        rev = entry["revision"]
        if type(rev) is not str or re.fullmatch(_REVISION_PATTERN, rev) is None:
            raise ValueError("%s[%d].revision requires a 64-hex observed revision" % (path, idx))
        if handle in seen:
            raise ValueError("%s[%d] duplicates handle %s" % (path, idx, handle))
        seen.add(handle)
        out.append({"handle": handle, "revision": rev})
    return out


def _raise_fields(prefix):
    raise ValueError("%s.fields requires 1-16 distinct printable field names" % prefix)


def _validate_item(item, index):
    prefix = "queries[%d]" % index
    if type(item) is not dict:
        raise ValueError("%s must be an object" % prefix)
    unknown = set(item) - _ITEM_FIELDS
    if unknown:
        raise ValueError("%s has unexpected fields: %s" % (prefix, ", ".join(sorted(unknown))))
    kind = item.get("kind")
    if type(kind) is str:
        kind = kind.strip().upper()
    if type(kind) is not str or kind not in QUERY_KINDS:
        raise ValueError("%s.kind must be one of: %s" % (prefix, ", ".join(QUERY_KINDS)))
    disallowed = set(item) - _ALLOWED_BY_KIND[kind]
    if disallowed:
        raise ValueError("%s (%s) does not accept fields: %s" % (prefix, kind, ", ".join(sorted(disallowed))))

    out = {"kind": kind}
    if "id" in item:
        out["id"] = _printable(item["id"], 64, prefix + ".id")
    if "target" in item:
        out["target"] = _target_ref(item["target"], prefix + ".target")
    if "targets" in item:
        targets = item["targets"]
        if type(targets) is not list or not 1 <= len(targets) <= MAX_OBJECT_BATCH:
            raise ValueError("%s.targets requires 1-%d handles or object names" % (prefix, MAX_OBJECT_BATCH))
        out["targets"] = [_target_ref(h, "%s.targets[%d]" % (prefix, i)) for i, h in enumerate(targets)]
        if len(set(out["targets"])) != len(out["targets"]):
            raise ValueError("%s.targets requires distinct targets" % prefix)
    if "observation_token" in item:
        tok = item["observation_token"]
        if type(tok) is not str or re.fullmatch(TOKEN_PATTERN, tok) is None:
            raise ValueError("%s.observation_token requires an exact observation token" % prefix)
        out["observation_token"] = tok
    if "cursor" in item:
        cur = item["cursor"]
        if type(cur) is not str or re.fullmatch(CURSOR_PATTERN, cur) is None:
            raise ValueError("%s.cursor requires an exact pagination cursor" % prefix)
        out["cursor"] = cur

    if kind == "SUMMARY":
        out["offset"] = _whole(item.get("offset", 0), 0, MAX_OFFSET, prefix + ".offset")
        out["limit"] = _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
        if "object_type" in item:
            if type(item["object_type"]) is not str or item["object_type"] not in OBJECT_TYPES:
                raise ValueError("%s.object_type is unsupported" % prefix)
            out["object_type"] = item["object_type"]
        if "types" in item:
            out["types"] = _choice_list(item["types"], OBJECT_TYPES, prefix + ".types", nonempty=False)
        if "collection" in item:
            out["collection"] = _printable(item["collection"], 128, prefix + ".collection")
        if "fields" in item:
            out["fields"] = [_printable(f, 64, "%s.fields[%d]" % (prefix, i)) for i, f in enumerate(item["fields"])] \
                if type(item["fields"]) is list and 1 <= len(item["fields"]) <= 16 else _raise_fields(prefix)
    elif kind == "SEARCH":
        out["pattern"] = _printable(item.get("pattern", ""), 128, prefix + ".pattern", allow_empty=True)
        types = []
        if "object_type" in item:
            if type(item["object_type"]) is not str or item["object_type"] not in OBJECT_TYPES:
                raise ValueError("%s.object_type is unsupported" % prefix)
            types.append(item["object_type"])
        if "types" in item:
            for t in _choice_list(item["types"], OBJECT_TYPES, prefix + ".types", nonempty=False):
                if t not in types: types.append(t)
        out["types"] = types
        for flag in ("selected", "visible"):
            if flag in item:
                if type(item[flag]) is not bool: raise ValueError("%s.%s must be boolean" % (prefix, flag))
                out[flag] = item[flag]
        for lbl in ("collection", "modifier", "material"):
            if lbl in item: out[lbl] = _printable(item[lbl], 128, prefix + "." + lbl)
        cov = item.get("coverage", "SCENE")
        if type(cov) is not str or cov not in COVERAGES: raise ValueError("%s.coverage must be SCENE or PAGE" % prefix)
        out["coverage"], out["limit"] = cov, _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
        if "offset" in item: out["offset"] = _whole(item["offset"], 0, MAX_OFFSET, prefix + ".offset")
        if "fields" in item:
            out["fields"] = [_printable(f, 64, "%s.fields[%d]" % (prefix, i)) for i, f in enumerate(item["fields"])] \
                if type(item["fields"]) is list and 1 <= len(item["fields"]) <= 16 else _raise_fields(prefix)
    elif kind == "OBJECT":
        if ("target" in out) == ("targets" in out):
            raise ValueError("%s (OBJECT) requires either target or targets, not both" % prefix)
        out["fields"] = _choice_list(
            item.get("fields", list(SECTIONS)), SECTIONS, prefix + ".fields",
            nonempty=True, aliases=_read_helpers.OBJECT_FIELD_ALIASES,
        )
        out["limit"] = _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
        if "frames" in item:
            frames = item["frames"]
            if (type(frames) is not list or not 1 <= len(frames) <= MAX_FRAMES
                    or any(type(f) is not int or abs(f) > 1048574 for f in frames) or len(set(frames)) != len(frames)):
                raise ValueError("%s.frames requires 1-%d distinct whole frame numbers" % (prefix, MAX_FRAMES))
            out["frames"] = list(frames)
    elif kind == "RELATIONSHIPS":
        if "target" not in out: raise ValueError("%s (RELATIONSHIPS) requires target" % prefix)
        direction = item.get("direction", "BOTH")
        if type(direction) is not str or direction not in DIRECTIONS:
            raise ValueError("%s.direction must be DEPENDENCIES, USES, or BOTH" % prefix)
        out["direction"] = direction
        out["fields"] = _choice_list(
            item.get("fields", list(RELATION_KINDS)), RELATION_KINDS, prefix + ".fields",
            nonempty=True, aliases=_read_helpers.RELATION_FIELD_ALIASES,
        )
        out["limit"] = _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
    elif kind == "DELTA":
        if "observation_token" not in out: raise ValueError("%s (DELTA) requires observation_token" % prefix)
        out["limit"] = _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
    elif kind == "SETTINGS":
        if "fields" in item:
            if type(item["fields"]) is not list or not 1 <= len(item["fields"]) <= 16:
                raise ValueError("%s.fields requires 1-16 field names" % prefix)
            out["fields"] = [_printable(f, 64, "%s.fields[%d]" % (prefix, i)) for i, f in enumerate(item["fields"])]
    elif kind == "DATA_PATH":
        if "path" not in item: raise ValueError("%s (DATA_PATH) requires path" % prefix)
        out["path"] = _printable(item["path"], MAX_PATH_CHARS, prefix + ".path")
        out["offset"] = _whole(item.get("offset", 0), 0, MAX_OFFSET, prefix + ".offset")
        out["limit"] = _whole(item.get("limit", READ_DEFAULT_ROWS), 1, MAX_ROWS, prefix + ".limit")
        out["depth"] = _whole(item.get("depth", 1), 1, 2, prefix + ".depth")
    elif kind == "BLEND_FILE":
        out["file"] = _printable(item.get("file", ""), MAX_FILE_CHARS, prefix + ".file", allow_empty=True).strip()
        if "list" in item: out["list"] = _printable(item["list"], MAX_LIST_CHARS, prefix + ".list").strip()
        out["offset"] = _whole(item.get("offset", 0), 0, MAX_OFFSET, prefix + ".offset")
        out["limit"] = _whole(item.get("limit", READ_DEFAULT_ROWS), 1, MAX_ROWS, prefix + ".limit")
    elif kind == "VERIFY":
        if "checks" not in item: raise ValueError("%s (VERIFY) requires checks" % prefix)
        out["checks"] = validate_checks(item["checks"])
        if "read_set" in item: out["read_set"] = _validate_read_set(item["read_set"], prefix + ".read_set")
    elif kind == "ASSEMBLY":
        if "assembly_id" in item: out["assembly_id"] = _printable(item["assembly_id"], 128, prefix + ".assembly_id")
        out["offset"] = _whole(item.get("offset", 0), 0, MAX_OFFSET, prefix + ".offset")
        out["limit"] = _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
    elif kind == "NODE_TYPE":
        if "node_type" in item and "node_types" in item:
            raise ValueError("%s (NODE_TYPE) accepts node_type or node_types, not both" % prefix)
        if "node_type" in item:
            out["node_type"] = _printable(item["node_type"], 128, prefix + ".node_type")
        if "node_types" in item:
            nts = item["node_types"]
            if type(nts) is not list or not 1 <= len(nts) <= MAX_NODE_TYPES:
                raise ValueError("%s.node_types requires 1-%d bl_idname strings" % (prefix, MAX_NODE_TYPES))
            out["node_types"] = [_printable(n, 128, "%s.node_types[%d]" % (prefix, i)) for i, n in enumerate(nts)]
            if len(set(out["node_types"])) != len(out["node_types"]):
                raise ValueError("%s.node_types requires distinct bl_idname strings" % prefix)
        if "pattern" in item:
            out["pattern"] = _printable(item["pattern"], 128, prefix + ".pattern", allow_empty=True)
        fam = item.get("family", "ALL")
        if type(fam) is not str or fam not in NODE_FAMILIES:
            raise ValueError("%s.family must be one of: %s" % (prefix, ", ".join(NODE_FAMILIES)))
        out["family"] = fam
        out["limit"] = _whole(item.get("limit", DEFAULT_NODE_TYPE_LIMIT), 1, MAX_NODE_TYPE_LIMIT, prefix + ".limit")
    elif kind == "SYSTEM_READINESS":
        if "domains" in item:
            out["domains"] = _choice_list(item["domains"], READINESS_DOMAINS, prefix + ".domains", nonempty=True)
    elif kind == "SLICE":
        if "ref" not in item:
            raise ValueError("%s (SLICE) requires ref (e.g. '$res_1')" % prefix)
        out["ref"] = _printable(item["ref"], 32, prefix + ".ref")
        if "path" in item:
            out["path"] = _printable(item["path"], MAX_PATH_CHARS, prefix + ".path", allow_empty=True)
        out["offset"] = _whole(item.get("offset", 0), 0, MAX_OFFSET, prefix + ".offset")
        out["limit"] = _whole(item.get("limit", 50), 1, MAX_PAGE, prefix + ".limit")
    elif kind == "ASSERTIONS":
        from . import scene_assertions
        if "checks" not in item:
            raise ValueError("%s (ASSERTIONS) requires checks" % prefix)
        out["checks"] = scene_assertions.validate_assertions(item["checks"])
    elif kind == "SCENE_DIFF":
        if "against" in item:
            out["against"] = _printable(item["against"], 128, prefix + ".against")
    if "verbose" in item:
        if type(item["verbose"]) is not bool:
            raise ValueError("%s.verbose must be boolean" % prefix)
        out["verbose"] = item["verbose"]
    return out


def validate_query(name, args):
    """Validate an ``angelo_query`` call standalone without touching Blender."""
    if type(name) is not str or name not in QUERY_NAMES or type(args) is not dict:
        raise ValueError("Unknown query tool or non-object arguments")
    schema = QUERY_SCHEMAS[name]
    if set(args) - set(schema["properties"]) or set(schema["required"]) - set(args):
        raise ValueError("Unexpected or missing angelo_query argument")
    queries = args["queries"]
    if type(queries) is not list or not 1 <= len(queries) <= MAX_QUERIES:
        raise ValueError("queries requires a list of 1-%d query items" % MAX_QUERIES)
    precision = normalize_precision(args.get("precision", DEFAULT_PRECISION), args.get("precision_mode"))
    normalized, seen_ids = [], set()
    for index, item in enumerate(queries):
        checked = _validate_item(item, index)
        qid = checked.get("id")
        if qid is not None:
            if qid in seen_ids: raise ValueError("Duplicate query id %r in queries" % qid)
            seen_ids.add(qid)
        normalized.append(checked)
    res = {"queries": normalized, "precision": precision, "precision_mode": "FULL" if precision == "FULL" else "COMPACT"}
    if "detail" in args:
        d_val = str(args["detail"]).strip().lower()
        if d_val not in ("delta", "summary", "full"):
            raise ValueError("detail must be delta, summary, or full")
        res["detail"] = d_val
    if "max_bytes" in args:
        res["max_bytes"] = _whole(args["max_bytes"], 512, 65536, "max_bytes")
    return res
