# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed Media Studio tools. Accounts, assets and references are explicit IDs."""

import uuid
from . import read_only

ID = {"type": "string", "format": "uuid"}
TEXT = {"type": "string", "maxLength": 16000}
REFERENCE = {"type": "object", "properties": {
    "source": {"type": "string", "enum": ["ATTACHMENT", "ASSET", "URL"]},
    "id": {"type": "string", "minLength": 1, "maxLength": 2048},
}, "required": ["source", "id"], "additionalProperties": False}
OPTIONS = {"type": "object", "properties": {
    "aspect": {"type": "string", "enum": ["1:1", "16:9", "9:16", "4:3", "3:4", "21:9"]},
    "resolution": {"type": "string", "maxLength": 8},   # The model's own values (catalog); the host refuses others.
    "duration": {"type": "integer", "minimum": 1, "maximum": 30},
    "audio": {"type": "boolean"},
    "quality": {"type": "string", "enum": ["auto", "low", "medium", "high"]},
    "background": {"type": "string", "enum": ["auto", "opaque", "transparent"]},
    "size": {"type": "string", "maxLength": 32},
    "polycount": {"type": "integer", "minimum": 48, "maximum": 2000000},   # The widest model's; each checks its own.
    "texture": {"type": "boolean"},
}, "additionalProperties": False}


def tool(name, description, properties, required=(), readonly=False, external=False):
    return {"name": "angelo_studio_" + name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": list(required), "additionalProperties": False},
            "annotations": {"readOnlyHint": readonly, "destructiveHint": False, "openWorldHint": external}}


STUDIO_TOOLS = [
    tool("catalog", "List Media Studio image/3D/video models, accounts, availability, controls & video $/s (no inference/keys).", {}, readonly=True),
    tool("list", "Search Media Studio library/folders (bounded metadata & asset IDs; untrusted data).", {
        "kind": {"type": "string", "enum": ["ALL", "IMAGE", "3D", "VIDEO"]},
        "folder": {"type": "string", "maxLength": 36}, "query": {"type": "string", "maxLength": 200},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        "offset": {"type": "integer", "minimum": 0, "maximum": 10000}}, readonly=True),
    tool("asset", "Inspect asset status, progress, outputs & optional preview (never auto-resubmit paid jobs).", {
        "asset_id": ID, "preview": {"type": "boolean"}}, ["asset_id"], readonly=True),
    tool("generate", "Generate image/3D/video with EXACT catalog connection_id/model after individual API billing approval (incl. Auto). Refs: attached/library IDs or public HTTPS URLs. Host monitors; no auto scene import or paid retry. Textured Meshy text-to-3D: 2 billable stages. Video: catalog options, frames [first,last] or refs, billed/s, kept in library if stopped.", {
        "connection_id": ID, "model": {"type": "string", "minLength": 1, "maxLength": 128},
        "prompt": TEXT, "options": OPTIONS, "references": {"type": "array", "items": REFERENCE, "maxItems": 4},
        "frames": {"type": "array", "items": REFERENCE, "maxItems": 2},
        "folder": {"type": "string", "maxLength": 36}}, ["connection_id", "model", "prompt"], external=True),
    tool("enhance", "Enhance image/3D prompt via AI Enhance account (or explicit connection_id/model) after approval. Returns suggestion + original; review before generating. No files/scene tools.", {
        "prompt": dict(TEXT, minLength=1), "kind": {"type": "string", "enum": ["IMAGE", "3D"]},
        "generation_model": {"type": "string", "minLength": 1, "maxLength": 128},
        "connection_id": ID, "model": {"type": "string", "minLength": 1, "maxLength": 128}},
        ["prompt", "kind", "generation_model"], external=True),
    tool("create_folder", "Create named folder in shared Media Studio library after approval.", {
        "name": {"type": "string", "minLength": 1, "maxLength": 100}}, ["name"]),
    tool("move_asset", "Move library asset to folder ID (or '' for Unfiled). No deletion.", {
        "asset_id": ID, "folder": {"type": "string", "maxLength": 36}}, ["asset_id", "folder"]),
    tool("import_image", "Copy an image attached to THIS chat into shared library after approval (no arbitrary paths/scene import).", {
        "reference_id": ID, "folder": {"type": "string", "maxLength": 36}}, ["reference_id"]),
    tool("import_3d", "Import one ready library GLB into bound scene after separate approval (native Undo + read-back; never auto-import).", {
        "asset_id": ID}, ["asset_id"]),
    tool("export", "Export ready library output to NEW workspace-relative path after approval (no overwrites/arbitrary paths; not undone by Blender Undo).", {
        "asset_id": ID, "path": {"type": "string", "minLength": 1, "maxLength": 1024},
        "output_index": {"type": "integer", "minimum": 0, "maximum": 3}}, ["asset_id", "path"]),
    tool("stop", "Stop local monitoring of live Studio asset (video requests provider cancel; cancellation/refund not guaranteed, submitted tasks may finish & bill).", {
        "asset_id": ID}, ["asset_id"]),
]
STUDIO_NAMES = frozenset(t["name"] for t in STUDIO_TOOLS)
STUDIO_USAGE = frozenset({"angelo_studio_generate", "angelo_studio_enhance"})


def _validate(value, schema):
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict) or set(value) - set(schema["properties"]) or set(schema.get("required", [])) - set(value):
            raise ValueError("Missing or unexpected Media Studio argument")
        return {k: _validate(v, schema["properties"][k]) for k, v in value.items()}
    if kind == "array":
        if not isinstance(value, list) or len(value) > schema.get("maxItems", 4):
            raise ValueError("Use at most four image references")
        return [_validate(v, schema["items"]) for v in value]
    if kind == "boolean" and type(value) is not bool:
        raise ValueError("Studio switches require true or false")
    if kind == "integer" and (type(value) is not int or not schema["minimum"] <= value <= schema["maximum"]):
        raise ValueError("Studio integer is outside the supported bounds")
    if kind == "string":
        if not isinstance(value, str) or len(value) > schema.get("maxLength", 36) or len(value.strip()) < schema.get("minLength", 0) or "\x00" in value:
            raise ValueError("Invalid Media Studio text or identifier")
        if schema.get("format") == "uuid":
            try:
                return str(uuid.UUID(value))
            except (ValueError, AttributeError):
                raise ValueError("Use the exact Studio account, asset or attachment UUID") from None
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("Unsupported Media Studio choice")
    return value


STUDIO_SCHEMAS = read_only.frozen({t["name"]: t["inputSchema"] for t in STUDIO_TOOLS})   # As registered, read only: an agent script's change to a spec's dict reaches no check (read_only).


def validate_studio(name, arguments):
    schema = STUDIO_SCHEMAS[name]
    args = _validate(arguments, schema)
    if name == "angelo_studio_enhance" and (("connection_id" in args) != ("model" in args)):
        raise ValueError("Enhancement overrides require both exact connection_id and model")
    for reference in args.get("references", []) + args.get("frames", []):
        if reference["source"] != "URL":
            reference["id"] = _validate(reference["id"], ID)
    if "folder" in args and args["folder"] not in {"", "ALL", "UNFILED"}:
        args["folder"] = _validate(args["folder"], ID)
    if name != "angelo_studio_list" and args.get("folder") in {"ALL", "UNFILED"}:
        args["folder"] = ""
    return args

# The validators above read these as registered, read only (read_only.seal; the tools' schemas keep the originals).
read_only.seal(globals(), 'ID')
