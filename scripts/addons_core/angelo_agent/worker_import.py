# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless asset import (FBX, GLB/glTF, OBJ, STL) for ``--background`` workers (NO_NUMPY_OK).

Mirrors ``worker_export``: validates paths lexically before resolution across macOS, Windows, and Linux,
rejects symlinks/junctions, private state roots, deny-read matches, and escaping referenced URIs/textures,
strips unsafe scripted drivers, enforces object/vertex caps, and auto-saves the working ``.blend``.
"""

import contextlib
import math
import os
import stat
import time
from pathlib import Path

from . import external_cli_protocol as protocol, external_requests
from .refusal_codes import RefusalError
from .routing import TOOLSET_VERSION
from .v330_asset_io_spec import (
    DEFAULT_MAX_OBJECTS,
    DEFAULT_MAX_VERTICES,
    MAX_BINARY_BYTES,
    MAX_IMPORT_OBJECTS,
    MAX_IMPORT_VERTICES,
    scan_referenced_uris,
)

IMPORT_EXT_TO_FORMAT = {
    ".fbx": "FBX", ".glb": "GLTF", ".gltf": "GLTF",
    ".usd": "USD", ".usdc": "USD", ".usda": "USD", ".usdz": "USD",
    ".obj": "OBJ", ".abc": "ABC", ".stl": "STL", ".ply": "PLY",
    ".step": "STEP", ".stp": "STEP", ".iges": "IGES", ".igs": "IGES", ".dxf": "DXF", ".dwg": "DWG", ".3dm": "3DM", ".ifc": "IFC",
    ".vrm": "VRM", ".vrma": "VRMA",
}
_SCANNED_FORMATS = frozenset({"FBX", "GLTF", "OBJ", "STL", "VRM", "VRMA"})
_CAD_IMPORT_FORMATS = frozenset({"STEP", "IGES", "DXF", "DWG", "3DM"})
_FORMAT_ALIASES = {"GLB": "GLTF", "USDC": "USD", "USDA": "USD", "USDZ": "USD", "STP": "STEP", "IGS": "IGES"}


def resolve_import_format(path, explicit_format=None):
    """Resolve canonical import format across all supported 3D & CAD formats."""
    suffix = Path(str(path or "")).suffix.lower()
    ext_fmt = IMPORT_EXT_TO_FORMAT.get(suffix)
    if explicit_format is not None and str(explicit_format).strip():
        fmt = str(explicit_format).strip().upper()
        fmt = _FORMAT_ALIASES.get(fmt, fmt)
        if fmt not in set(IMPORT_EXT_TO_FORMAT.values()):
            raise ValueError(f"Unsupported import format {explicit_format!r}")
        if ext_fmt is None or ext_fmt != fmt:
            raise ValueError(f"File extension {suffix!r} does not match import format {fmt}")
        return fmt
    if ext_fmt is None:
        raise ValueError(f"Unsupported import extension {suffix!r}; supported: {sorted(IMPORT_EXT_TO_FORMAT)}")
    return ext_fmt


def _validate_source_text(raw_file):
    if not isinstance(raw_file, str) or not raw_file.strip():
        raise ValueError("file must be a non-empty path to an FBX, GLB, glTF, OBJ, or STL asset")
    text = raw_file.strip()
    if "\0" in text or any(ord(c) < 32 or ord(c) == 127 or c in ("\x85", "\u2028", "\u2029") for c in text):
        raise ValueError("file path contains NUL or control characters")
    if "://" in text:
        raise ValueError("file path cannot use a remote or URI scheme")
    if ".." in Path(text.replace("\\", "/")).parts:
        raise ValueError("file path cannot contain '..' path traversal")
    return text


def prepare_background_import(raw_file, *, target_dir, asset_format=None, max_vertices=DEFAULT_MAX_VERTICES,
                              state_directory=None, environ=None):
    """Validate and resolve a confined read-only asset import path for ``mode='background'``."""
    from .external_background_paths import _is_private_path, check_no_link_ancestors
    from .v300_path_guard import _enforce_deny_read

    cleaned = _validate_source_text(raw_file)
    candidate = Path(os.path.expanduser(cleaned))
    if not candidate.is_absolute():
        candidate = Path(target_dir) / candidate
    raw_norm = Path(os.path.abspath(str(candidate)))
    check_no_link_ancestors(raw_norm, include_leaf=True, label="import file")
    if _is_private_path(raw_norm, state_directory=state_directory, environ=environ):
        raise ValueError("Import file cannot be inside Angelo's private state directories")
    try:
        info = os.lstat(raw_norm)
    except FileNotFoundError:
        raise ValueError(f"Import file not found: {raw_norm.name}") from None
    except OSError as error:
        raise ValueError(f"Cannot inspect import file: {error.strerror or error}") from None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Import file must be a regular file")
    resolved = raw_norm.resolve()
    if _is_private_path(resolved, state_directory=state_directory, environ=environ):
        raise ValueError("Import file cannot be inside Angelo's private state directories")
    if int(info.st_size) > MAX_BINARY_BYTES:
        raise ValueError(f"Import file exceeds {MAX_BINARY_BYTES} byte limit ({info.st_size} bytes)")
    try:
        _enforce_deny_read(raw_norm, resolved)
        canon_fmt = resolve_import_format(resolved, asset_format)
        if canon_fmt in _SCANNED_FORMATS:
            scan_referenced_uris(resolved, canon_fmt, max_vertices=int(max_vertices))
    except RefusalError as error:
        raise ValueError(str(error)) from None
    return resolved, canon_fmt


def background_session_import(session, *, source_file, asset_format=None, scale=1.0,
                              max_objects=DEFAULT_MAX_OBJECTS, max_vertices=DEFAULT_MAX_VERTICES):
    """Execute ``angelo_import_file`` on an active ``BackgroundSession`` with live policy & preview sync."""
    from .external_background_paths import _project_text, _projection_roots

    if session.is_expired():
        session.close()
        if callable(session._on_expired):
            with contextlib.suppress(Exception):
                session._on_expired(session)
        return protocol.envelope("unavailable", "This background file session closed after being idle.",
                                 toolset_version=TOOLSET_VERSION, result={"reason": "no_file"})
    if session.read_only:
        return protocol.envelope(
            "refused",
            "This background session is read-only; open the file in Angelo's window to import assets.",
            toolset_version=TOOLSET_VERSION,
        )
    denied = session._check_live_connection(steering=True)
    if denied is not None:
        code, message = denied
        cli_code = "refused" if code == "organization_policy" else ("unavailable" if code not in protocol.EXIT_CODES else code)
        return protocol.envelope(cli_code, message, toolset_version=TOOLSET_VERSION,
                                 result={"reason": code} if code in ("organization_policy", "not_connected") else None)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(float(scale)) or not (1e-5 <= float(scale) <= 10000.0):
        return protocol.envelope("invalid", "scale must be a finite number between 1e-5 and 10000", toolset_version=TOOLSET_VERSION)
    if isinstance(max_objects, bool) or not isinstance(max_objects, int) or not (1 <= max_objects <= MAX_IMPORT_OBJECTS):
        return protocol.envelope("invalid", f"max_objects must be an integer between 1 and {MAX_IMPORT_OBJECTS}", toolset_version=TOOLSET_VERSION)
    if isinstance(max_vertices, bool) or not isinstance(max_vertices, int) or not (1 <= max_vertices <= MAX_IMPORT_VERTICES):
        return protocol.envelope("invalid", f"max_vertices must be an integer between 1 and {MAX_IMPORT_VERTICES}", toolset_version=TOOLSET_VERSION)
    try:
        src_path, fmt = prepare_background_import(
            source_file, target_dir=session.target.parent, asset_format=asset_format,
            max_vertices=max_vertices, state_directory=session.state_directory, environ=session.environ,
        )
    except ValueError as error:
        return protocol.envelope("invalid", str(error), toolset_version=TOOLSET_VERSION)
    with session._lock:
        if session._closed:
            return protocol.envelope("unavailable", "This background file session has closed.",
                                     toolset_version=TOOLSET_VERSION)
        session.last_used = time.monotonic()
        session._schedule_idle_check()
    try:
        report = session.client.import_file(
            src_path, asset_format=fmt, scale=float(scale),
            max_objects=max_objects, max_vertices=max_vertices,
        )
    except Exception as error:  # noqa: BLE001
        return protocol.envelope("unavailable", f"Background import failed: {error}",
                                 toolset_version=TOOLSET_VERSION)
    with session._lock:
        session.dirty_calls += 1
        has_preview = session._preview is not None
    if has_preview:
        session._refresh_preview(force=True)
    roots = _projection_roots(session.state_directory, session.environ)
    projected = external_requests.project(report, roots) if report is not None else None
    count = (projected or {}).get("object_count", 0)
    return protocol.envelope("ok", _project_text(f"Imported {count} object(s) from {src_path.name} ({fmt})", roots),
                             toolset_version=TOOLSET_VERSION, result=projected)


def import_into_scene(bpy, window, resolved, *, asset_format=None, scale=1.0,
                      max_objects=DEFAULT_MAX_OBJECTS, max_vertices=DEFAULT_MAX_VERTICES):
    """Safely import a pre-validated regular file ``resolved`` into ``window.scene`` (shared by Option A & B)."""
    from . import v330_asset_io_ops as aio

    resolved = Path(resolved)
    fmt = resolve_import_format(resolved, asset_format)
    try:
        if fmt == "GLB":
            from .server_worker_session import vet_glb_file
            vet_glb_file(resolved)
        elif fmt in _SCANNED_FORMATS:
            scan_referenced_uris(resolved, fmt, max_vertices=int(max_vertices))
    except RefusalError as err:
        raise ValueError(str(err)) from None
    scene = window.scene if window is not None else bpy.context.scene
    view_layer = window.view_layer if window is not None else bpy.context.view_layer
    existing_imgs = aio._snapshot_live_images()
    before = aio._snapshot_uids()
    override_kw = {"scene": scene, "view_layer": view_layer}
    if window is not None:
        override_kw["window"] = window
    try:
        with bpy.context.temp_override(**override_kw):
            res = _invoke_headless_importer(bpy, scene, fmt, resolved)
    except Exception as exc:  # noqa: BLE001
        aio._remove_datablocks([b for bs in aio._new_datablocks(before).values() for b in bs])
        raise ValueError(f"Asset import failed for {fmt}: {exc}") from exc

    created = aio._new_datablocks(before)
    all_new, new_objects = [b for bs in created.values() for b in bs], created["objects"]
    if "FINISHED" not in (res or set()):
        aio._remove_datablocks(all_new)
        raise ValueError(f"Asset importer did not finish cleanly for {resolved.name}")
    try:
        aio._guard_images_post_import(existing_imgs, created["images"], resolved.parent, all_new)
    except RefusalError as err:
        raise ValueError(str(err)) from None

    total_vertices, _total_edges, _total_faces = aio._mesh_counts(new_objects)
    if len(new_objects) > max_objects:
        aio._remove_datablocks(all_new)
        raise ValueError(f"Imported object count ({len(new_objects)}) exceeds max_objects ({max_objects})")
    if total_vertices > max_vertices:
        aio._remove_datablocks(all_new)
        raise ValueError(f"Imported total vertices ({total_vertices}) exceeds max_vertices ({max_vertices})")

    for obj in new_objects:
        if obj.name not in scene.collection.objects and not any(c in scene.collection.children_recursive for c in obj.users_collection):
            scene.collection.objects.link(obj)
    if scale != 1.0 and new_objects:
        new_set = set(new_objects)
        roots = [o for o in new_objects if o.parent is None or o.parent not in new_set] or [new_objects[0]]
        for root in roots:
            root.scale = tuple(c * scale for c in root.scale)
            if len(roots) > 1:
                root.location = tuple(c * scale for c in root.location)
    stripped_drivers = aio._strip_unsafe_drivers(all_new)
    view_layer.update()
    from . import scene_queries
    summary = []
    for o in new_objects:
        row = {"name": o.name, "type": o.type}
        try:
            row["handle"] = scene_queries.object_handle(o)
            if window is not None:
                row["object_revision"] = scene_queries.object_revision(window, o)
        except Exception:  # noqa: BLE001 - best-effort handle/revision on freshly imported objects.
            pass
        if o.type == "MESH" and o.data is not None:
            row["vertices"] = len(o.data.vertices)
            row["faces"] = len(o.data.polygons)
            if o.data.shape_keys is not None:
                row["shape_keys"] = len(o.data.shape_keys.key_blocks)
        elif o.type == "ARMATURE" and o.data is not None:
            row["bones"] = len(o.data.bones)
        summary.append(row)
    return {
        "imported_objects": summary,
        "object_count": len(new_objects),
        "total_vertices": total_vertices,
        "format": fmt,
        "file": resolved.name,
        "stripped_drivers": stripped_drivers,
    }


def handle_worker_import(host, request):
    """WorkerHost handler for ``op == 'import_file'``: re-confines lexically, imports safely, and saves."""
    raw_file = request.get("source_path")
    if not raw_file:
        raise ValueError("import_file requires source_path")
    scale = float(request.get("scale", 1.0))
    if not math.isfinite(scale) or not (1e-5 <= scale <= 10000.0):
        raise ValueError("scale must be a finite number between 1e-5 and 10000")
    max_objects = int(request.get("max_objects", DEFAULT_MAX_OBJECTS))
    max_vertices = int(request.get("max_vertices", DEFAULT_MAX_VERTICES))
    if not (1 <= max_objects <= MAX_IMPORT_OBJECTS):
        raise ValueError(f"max_objects must be between 1 and {MAX_IMPORT_OBJECTS}")
    if not (1 <= max_vertices <= MAX_IMPORT_VERTICES):
        raise ValueError(f"max_vertices must be between 1 and {MAX_IMPORT_VERTICES}")

    part_dir = Path(host.part).resolve().parent
    resolved, fmt = prepare_background_import(
        str(raw_file), target_dir=part_dir, asset_format=request.get("asset_format"),
        max_vertices=max_vertices, state_directory=host.ui.state_directory(),
    )
    report = import_into_scene(
        host.bpy, host.ui.main_window(), resolved,
        asset_format=fmt, scale=scale, max_objects=max_objects, max_vertices=max_vertices,
    )
    saved = host.save()
    report.update({
        "saved": saved,
        "saved_identity": host._last_saved_identity if saved else None,
        "layout": host.layout() if saved else None,
        "revision": host.revision,
    })
    return report


def _invoke_headless_importer(bpy, scene, fmt, resolved):
    from . import v330_asset_io_ops as aio
    if fmt in _SCANNED_FORMATS:
        return aio._invoke_importer(fmt, resolved)
    p = str(resolved)
    if fmt == "USD":
        return aio._call_op(bpy.ops.wm.usd_import, filepath=p)
    if fmt == "ABC":
        return aio._call_op(bpy.ops.wm.alembic_import, filepath=p)
    if fmt == "PLY":
        return aio._call_op(bpy.ops.wm.ply_import, filepath=p)
    if fmt == "IFC":
        from . import arch_ifc_ops
        arch_ifc_ops.apply_arch_ifc_io(bpy.context, {"parameters": {"operation": "IMPORT_IFC", "filepath": p}})
        return {"FINISHED"}
    if fmt in _CAD_IMPORT_FORMATS:
        from . import cad_import_ops
        _parsed_fmt, verts, faces, edges = cad_import_ops._detect_and_parse_cad(p, None, fmt, 1.0)
        cad_import_ops.materialize_cad_object(scene, resolved.stem[:48] or "CAD_Import", verts, faces, edges, None, create_dims=False)
        return {"FINISHED"}
    raise ValueError(f"Unsupported import format: {fmt}")
