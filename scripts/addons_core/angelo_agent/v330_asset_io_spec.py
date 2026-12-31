# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Managed Asset I/O (``asset_import``, ``asset_export``) schemas and referenced-URI sandbox entry (NO_NUMPY_OK)."""

import os
from pathlib import Path

from . import pmx_format
from .action_schema_types import ALIAS, HANDLE, array, boolean, enum, integer, nullable, number, obj, text, vector
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path
from .v330_asset_io_scan import (  # noqa: F401
    _extract_mtl_texture_path,
    _validate_ref_uri,
    scan_asset_file,
)

ASSET_EXPORT_FORMATS = ("GLTF", "FBX", "OBJ", "STL", "VRM", "VRM0", "VRMA")
ASSET_IMPORT_FORMATS = ("GLTF", "FBX", "OBJ", "STL", "PMX", "VRM", "VRMA")
ASSET_IO_FORMATS = ASSET_IMPORT_FORMATS
EXT_TO_FORMAT = {
    ".gltf": "GLTF", ".glb": "GLTF", ".fbx": "FBX", ".obj": "OBJ", ".stl": "STL", ".pmx": "PMX",
    ".vrm": "VRM", ".vrma": "VRMA",
}
GLTF_EXPORT_MATERIALS = ("EXPORT", "PLACEHOLDER", "VIEWPORT", "NONE")

MAX_SCAN_BYTES = 64 * 1024 * 1024
MAX_BINARY_BYTES = 128 * 1024 * 1024
MAX_DATA_URI_BYTES = 32 * 1024 * 1024
MAX_REFERENCED_URIS = 512
DEFAULT_MAX_OBJECTS, MAX_IMPORT_OBJECTS = 64, 16384
DEFAULT_MAX_VERTICES, MAX_IMPORT_VERTICES = 250_000, 20_000_000
ASSET_IMPORT_PROFILES = ("STANDARD", "ARCH_ASSEMBLY")

ASSET_IMPORT_SCHEMA = obj({
    "path": text(1024),
    "format": nullable(enum(ASSET_IMPORT_FORMATS)),
    "profile": enum(ASSET_IMPORT_PROFILES, "STANDARD"),
    "collection": nullable(text(64)),
    "alias": ALIAS,
    "scale": number(1e-5, 10000.0, 1.0),
    "offset": vector([0.0, 0.0, 0.0]),
    "name_prefix": nullable(text(32)),
    "merge_objects": boolean(False),
    "max_objects": integer(1, MAX_IMPORT_OBJECTS, DEFAULT_MAX_OBJECTS),
    "max_vertices": integer(1, MAX_IMPORT_VERTICES, DEFAULT_MAX_VERTICES),
}, required=("path",))

ASSET_EXPORT_SCHEMA = obj({
    "path": text(1024),
    "format": nullable(enum(ASSET_EXPORT_FORMATS)),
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
        "Workspace-sandboxed GLTF/GLB/FBX/OBJ/STL/PMX/VRM/VRMA import with referenced-URI confinement, symlink rejection, "
        "object/vertex caps, optional name_prefix/offset version placement, canonical collection membership, and driver stripping."
    ),
    "asset_export": (
        "Workspace-sandboxed GLTF/GLB/FBX/OBJ/STL/VRM/VRM0/VRMA export deferred cleanly to post-verify commit publication "
        "(zero disk writes during staging/preview) with atomic temp-dir staging, rollback, and scope validation."
    ),
}


def infer_asset_format(path, explicit_format=None, *, allowed_formats=None):
    """Return canonical format in ``allowed_formats`` (default ``ASSET_IO_FORMATS``) matching extension."""
    allowed = tuple(allowed_formats) if allowed_formats is not None else ASSET_IO_FORMATS
    suffix = Path(str(path or "")).suffix.lower()
    ext_fmt = EXT_TO_FORMAT.get(suffix)
    if explicit_format is not None:
        fmt = str(explicit_format).strip().upper()
        if fmt not in allowed:
            raise RefusalError(f"Unsupported asset format {explicit_format!r}; expected {allowed}", code="VALIDATION")
        if fmt == "VRM0" and suffix == ".vrm":
            return fmt
        if ext_fmt is None or ext_fmt not in allowed:
            allowed_exts = sorted(k for k, v in EXT_TO_FORMAT.items() if v == fmt)
            if fmt == "VRM0":
                allowed_exts = [".vrm"]
            raise RefusalError(f"Asset path extension {suffix!r} is unsupported for format {fmt}; expected {allowed_exts}", code="VALIDATION")
        if ext_fmt != fmt:
            raise RefusalError(f"Asset path extension {suffix!r} ({ext_fmt}) does not match format {fmt}", code="VALIDATION")
        return fmt
    if ext_fmt is None or ext_fmt not in allowed:
        allowed_exts = sorted(k for k, v in EXT_TO_FORMAT.items() if v in allowed)
        raise RefusalError(f"Cannot infer asset format from extension {suffix!r}; expected {allowed_exts}", code="VALIDATION")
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


def _check_pmx_case_symlink(base_dir, norm_rel, raw_tex):
    """Refuse case-insensitively matched symlinks/junctions across macOS, Windows, and Linux."""
    cur = base_dir
    for part in Path(norm_rel).parts:
        if part in ("", "."):
            continue
        if part == "..":
            cur = cur.parent
            try:
                cur.relative_to(base_dir)
            except ValueError as exc:
                raise RefusalError(f"Referenced path in PMX texture escapes asset directory: {raw_tex!r}", code="READ_ONLY") from exc
            continue
        try:
            names = os.listdir(cur)
        except OSError:
            return
        matched = [part] if part in names else sorted(n for n in names if n.lower() == part.lower())
        if not matched:
            return
        nxt = cur / matched[0]
        if nxt.is_symlink() or getattr(nxt, "is_junction", lambda: False)():
            raise RefusalError(f"Referenced PMX texture traverses or targets a symlink: {raw_tex!r}", code="READ_ONLY")
        cur = nxt


def _scan_pmx(resolved, file_size, limits):
    """Validate PMX structure, vertex budget, and every texture path under strict asset-dir confinement."""
    max_pmx = min(int(limits.get("binary", MAX_BINARY_BYTES)), pmx_format.MAX_BYTES)
    try:
        actual_size = int(resolved.stat().st_size)
    except OSError as exc:
        raise RefusalError(f"Invalid PMX asset file: {exc}", code="VALIDATION") from exc
    if actual_size > max_pmx or int(file_size) > max_pmx:
        raise RefusalError(
            f"PMX asset file exceeds {max_pmx} byte limit ({max(actual_size, int(file_size))} bytes)",
            code="LIMIT_EXCEEDED",
        )
    try:
        with open(resolved, "rb") as fh:
            raw = fh.read(max_pmx + 1)
    except OSError as exc:
        raise RefusalError(f"Invalid PMX asset file: {exc}", code="VALIDATION") from exc
    if len(raw) > max_pmx:
        raise RefusalError(f"PMX asset file exceeds {max_pmx} byte limit", code="LIMIT_EXCEEDED")
    try:
        parsed = pmx_format.read_bytes(raw)
    except pmx_format.PmxError as exc:
        raise RefusalError(f"Invalid PMX asset file: {exc}", code="VALIDATION") from exc
    v_count = len(parsed.get("vertices") or ())
    if v_count > limits["max_vertices"]:
        raise RefusalError(f"PMX declared vertices ({v_count}) exceed max_vertices ({limits['max_vertices']})", code="LIMIT_EXCEEDED")
    textures = parsed.get("textures") or ()
    if len(textures) > limits["uris"]:
        raise RefusalError(f"PMX exceeds {limits['uris']} referenced textures", code="LIMIT_EXCEEDED")
    base_dir, refs, sized, total_bytes = resolved.parent, [], {resolved}, max(int(file_size), len(raw))
    for raw_tex in textures:
        if not isinstance(raw_tex, str):
            raise RefusalError("Invalid non-string texture path in PMX", code="VALIDATION")
        if not raw_tex.strip():
            continue
        ref_path, _ = _validate_ref_uri(
            raw_tex, base_dir, base_dir, allow_data_uri=False, kind="PMX texture", max_data_uri_bytes=limits["data_uri"],
        )
        _check_pmx_case_symlink(base_dir, raw_tex.strip().replace("\\", "/"), raw_tex)
        disk_match = pmx_format.texture_path(str(base_dir), raw_tex, max_parent_levels=0)
        if disk_match is not None:
            actual = require_read_path(disk_match, forbid_symlinks=True)
            try:
                actual.relative_to(base_dir)
            except ValueError as exc:
                raise RefusalError(f"Resolved PMX texture escapes asset directory: {raw_tex!r}", code="READ_ONLY") from exc
            ref_path = actual
        if ref_path is not None:
            if ref_path not in sized and ref_path.is_file():
                sized.add(ref_path)
                total_bytes += int(ref_path.stat().st_size)
                if total_bytes > limits["binary"]:
                    raise RefusalError(f"Referenced asset files exceed {limits['binary']} byte total limit", code="LIMIT_EXCEEDED")
            refs.append(ref_path)
    return refs, 0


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
    if canon_fmt == "PMX":
        refs, data_uris = _scan_pmx(resolved, file_size, limits)
    else:
        refs, data_uris = scan_asset_file(resolved, canon_fmt, file_size, limits)
    return {
        "path": str(resolved), "format": canon_fmt, "file_bytes": file_size,
        "referenced_files": [str(r) for r in refs], "embedded_data_uris": data_uris,
    }


def _canon_asset_import(result, raw):
    p = result["parameters"]
    p["path"] = _screen_top_level_path(p["path"], "path")
    p["format"] = infer_asset_format(p["path"], p.get("format"), allowed_formats=ASSET_IMPORT_FORMATS)
    prefix = p.get("name_prefix")
    if isinstance(prefix, str) and prefix.lower().startswith("__angelo_"):
        raise RefusalError("asset_import 'name_prefix' cannot use reserved internal '__angelo_' prefix", code="VALIDATION")
    raw_p = (raw.get("parameters") or {}) if isinstance(raw, dict) else {}
    if p.get("profile") == "ARCH_ASSEMBLY":
        if "max_objects" not in raw_p:
            p["max_objects"] = 8192
        if "max_vertices" not in raw_p:
            p["max_vertices"] = 10_000_000
    else:
        if p.get("max_objects", DEFAULT_MAX_OBJECTS) > 128:
            raise ValueError("asset_import STANDARD profile caps max_objects at 128; use profile='ARCH_ASSEMBLY' for CAD/BIM assemblies")
        if p.get("max_vertices", DEFAULT_MAX_VERTICES) > 2_000_000:
            raise ValueError("asset_import STANDARD profile caps max_vertices at 2,000,000; use profile='ARCH_ASSEMBLY' for CAD/BIM assemblies")


def _canon_asset_export(result, _raw):
    p = result["parameters"]
    p["path"] = _screen_top_level_path(p["path"], "path")
    p["format"] = infer_asset_format(p["path"], p.get("format"), allowed_formats=ASSET_EXPORT_FORMATS)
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
