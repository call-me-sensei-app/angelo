# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Managed Asset I/O (``asset_import``, ``asset_export``) schemas and referenced-URI sandbox entry (NO_NUMPY_OK)."""

from pathlib import Path

from .action_schema_types import ALIAS, HANDLE, array, boolean, enum, integer, nullable, number, obj, text
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path
from .v330_asset_io_scan import (  # noqa: F401
    _extract_mtl_texture_path,
    _validate_ref_uri,
    scan_asset_file,
)

ASSET_IO_FORMATS = ("GLTF", "FBX", "OBJ", "STL")
EXT_TO_FORMAT = {".gltf": "GLTF", ".glb": "GLTF", ".fbx": "FBX", ".obj": "OBJ", ".stl": "STL"}
GLTF_EXPORT_MATERIALS = ("EXPORT", "PLACEHOLDER", "VIEWPORT", "NONE")

MAX_SCAN_BYTES = 64 * 1024 * 1024
MAX_BINARY_BYTES = 128 * 1024 * 1024
MAX_DATA_URI_BYTES = 32 * 1024 * 1024
MAX_REFERENCED_URIS = 512
DEFAULT_MAX_OBJECTS, MAX_IMPORT_OBJECTS = 64, 128
DEFAULT_MAX_VERTICES, MAX_IMPORT_VERTICES = 250_000, 2_000_000

ASSET_IMPORT_SCHEMA = obj({
    "path": text(1024),
    "format": nullable(enum(ASSET_IO_FORMATS)),
    "collection": nullable(text(64)),
    "alias": ALIAS,
    "scale": number(1e-5, 10000.0, 1.0),
    "merge_objects": boolean(False),
    "max_objects": integer(1, MAX_IMPORT_OBJECTS, DEFAULT_MAX_OBJECTS),
    "max_vertices": integer(1, MAX_IMPORT_VERTICES, DEFAULT_MAX_VERTICES),
}, required=("path",))

ASSET_EXPORT_SCHEMA = obj({
    "path": text(1024),
    "format": nullable(enum(ASSET_IO_FORMATS)),
    "targets": nullable(array(HANDLE, 0, 128)),
    "collection": nullable(text(64)),
    "selection_only": boolean(True),
    "apply_modifiers": boolean(True),
    "export_materials": enum(GLTF_EXPORT_MATERIALS, "EXPORT"),
    "draco": boolean(False),
    "overwrite": boolean(True),
}, required=("path",))

V330_ASSET_IO_SCHEMAS = {"asset_import": ASSET_IMPORT_SCHEMA, "asset_export": ASSET_EXPORT_SCHEMA}
V330_ASSET_IO_CREATE_KINDS = frozenset({"asset_import"})
V330_ASSET_IO_SCENE_KINDS = frozenset({"asset_export"})
V330_ASSET_IO_CREATES = {"asset_import": ("object", "mesh", "materials", "images", "armature")}
V330_ASSET_IO_MUTATIONS = {
    "asset_import": ("scene", "object", "mesh", "materials", "images", "armature", "collections"),
    "asset_export": ("scene",),
}
V330_ASSET_IO_GEOMETRY_KEEPS = frozenset({"asset_import", "asset_export"})
V330_ASSET_IO_NOTES = {
    "asset_import": (
        "Workspace-sandboxed GLTF/GLB/FBX/OBJ/STL import with referenced-URI confinement, symlink rejection, "
        "object/vertex caps, canonical collection membership, and non-simple scripted driver stripping."
    ),
    "asset_export": (
        "Workspace-sandboxed GLTF/GLB/FBX/OBJ/STL export deferred cleanly to post-verify commit publication "
        "(zero disk writes during staging/preview) with atomic temp-dir staging, rollback, and scope validation."
    ),
}


def infer_asset_format(path, explicit_format=None):
    """Return canonical format in ``ASSET_IO_FORMATS`` and require the file extension to match."""
    suffix = Path(str(path or "")).suffix.lower()
    ext_fmt = EXT_TO_FORMAT.get(suffix)
    if explicit_format is not None:
        fmt = str(explicit_format).strip().upper()
        if fmt not in ASSET_IO_FORMATS:
            raise RefusalError(f"Unsupported asset format {explicit_format!r}; expected {ASSET_IO_FORMATS}", code="VALIDATION")
        if ext_fmt is None:
            allowed = sorted(k for k, v in EXT_TO_FORMAT.items() if v == fmt)
            raise RefusalError(f"Asset path extension {suffix!r} is unsupported for format {fmt}; expected {allowed}", code="VALIDATION")
        if ext_fmt != fmt:
            raise RefusalError(f"Asset path extension {suffix!r} ({ext_fmt}) does not match format {fmt}", code="VALIDATION")
        return fmt
    if ext_fmt is None:
        raise RefusalError(f"Cannot infer asset format from extension {suffix!r}; expected {sorted(EXT_TO_FORMAT)}", code="VALIDATION")
    return ext_fmt


def _screen_top_level_path(raw_path, field_name="path"):
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise RefusalError(f"{field_name} must be a non-empty string", code="VALIDATION")
    if "\0" in raw_path or any(ord(c) < 32 or ord(c) == 127 or c in ("\x85", "\u2028", "\u2029") for c in raw_path):
        raise RefusalError(f"{field_name} contains NUL or control characters", code="READ_ONLY")
    stripped = raw_path.strip()
    if "://" in stripped:
        raise RefusalError(f"{field_name} cannot use a remote or URI scheme", code="READ_ONLY")
    if ".." in Path(stripped.replace("\\", "/")).parts:
        raise RefusalError(f"{field_name} cannot contain '..' path traversal", code="READ_ONLY")
    return stripped


def scan_referenced_uris(resolved_path, fmt=None, *, max_vertices=None):
    """Validate top-level asset path, size bounds, and every referenced URI/MTL/texture under confinement."""
    resolved = require_read_path(resolved_path, forbid_symlinks=True)
    if not resolved.is_file():
        raise RefusalError(f"Asset file not found: {resolved}", code="VALIDATION")
    canon_fmt = infer_asset_format(resolved, fmt)
    file_size = int(resolved.stat().st_size)
    if file_size > MAX_BINARY_BYTES:
        raise RefusalError(f"Asset file exceeds {MAX_BINARY_BYTES} byte limit ({file_size} bytes)", code="LIMIT_EXCEEDED")
    limits = {
        "scan": MAX_SCAN_BYTES,
        "binary": MAX_BINARY_BYTES,
        "data_uri": MAX_DATA_URI_BYTES,
        "uris": MAX_REFERENCED_URIS,
        "max_vertices": int(max_vertices) if max_vertices is not None else MAX_IMPORT_VERTICES,
    }
    refs, data_uris = scan_asset_file(resolved, canon_fmt, file_size, limits)
    return {
        "path": str(resolved), "format": canon_fmt, "file_bytes": file_size,
        "referenced_files": [str(r) for r in refs], "embedded_data_uris": data_uris,
    }


def _canon_asset_import(result, _raw):
    p = result["parameters"]
    p["path"] = _screen_top_level_path(p["path"], "path")
    p["format"] = infer_asset_format(p["path"], p.get("format"))


def _canon_asset_export(result, _raw):
    p = result["parameters"]
    p["path"] = _screen_top_level_path(p["path"], "path")
    p["format"] = infer_asset_format(p["path"], p.get("format"))
    targets = p.get("targets")
    collection = p.get("collection")
    if targets is not None and len(targets) == 0:
        raise RefusalError("asset_export 'targets' cannot be an empty list; omit it or provide handles", code="VALIDATION")
    if targets and collection:
        raise RefusalError("asset_export cannot specify both 'targets' and 'collection'", code="VALIDATION")
    if (targets or collection) and p.get("selection_only") is False:
        raise RefusalError("asset_export cannot combine selection_only=False with 'targets' or 'collection'", code="VALIDATION")


def v330_asset_io_spec_rules():
    return {"asset_import": _canon_asset_import, "asset_export": _canon_asset_export}


def v330_asset_io_references(operation):
    if operation.get("kind") != "asset_export":
        return []
    return [t for t in ((operation.get("parameters") or {}).get("targets") or ()) if isinstance(t, str)]


def v330_asset_io_work_counts(kind, _params, base_counts):
    if kind not in V330_ASSET_IO_SCHEMAS:
        return None
    return int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
