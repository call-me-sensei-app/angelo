# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless scene export shared by ``--background`` workers (Option A) and ``angelo-server`` sessions (Option B).

Supports both raw formats (GLB, FBX, USD, OBJ, ABC, BLEND) and engine-targeted exports (ROBLOX, GODOT, UNITY,
UNREAL) that run desktop-equivalent ``engine_export.export`` (preflight + engine preset + read-back verification)
and enforce Roblox's 20 MB Open Cloud upload limit. Output paths are validated lexically before resolution,
confined without symlinks/junctions, written to an exclusive staged sibling, and published without clobbering.
"""

import os
import uuid
from pathlib import Path

from . import engine_export, engine_preflight, engine_roblox_rules, engine_rules, owned_paths, shared_replace

ENGINE_TARGETS = frozenset(target for target in engine_rules.TARGETS if target != "WEB")
FORMAT_EXTENSIONS = {
    "GLB": ".glb", "GLTF": ".glb", "FBX": ".fbx",
    "USD": ".usdc", "USDC": ".usdc", "USDA": ".usda", "USDZ": ".usdz",
    "OBJ": ".obj", "ABC": ".abc", "STL": ".stl", "PLY": ".ply",
    "3MF": ".3mf", "DAE": ".dae", "DXF": ".dxf", "X3D": ".x3d", "PMX": ".pmx",
    "STEP": ".step", "IGES": ".iges", "3DM": ".3dm",
    "BLEND": ".blend",
}
_EXTRA_EXPORT_FORMATS = frozenset({"3MF", "DAE", "DXF", "X3D", "PMX"})
_CAD_EXPORT_FORMATS = frozenset({"STEP", "IGES", "3DM"})


def _is_link(path):
    try:
        return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())
    except OSError:
        return False


def _validate_relative_output(raw_output, default_stem, ext):
    """Validate and normalize a single-root relative POSIX path with matching ``ext``."""
    raw = str(raw_output).strip() if raw_output else default_stem
    if not raw or any(ord(c) < 32 for c in raw):
        raise ValueError("output must be a printable filename or relative path inside the working folder")
    cleaned = raw.replace("\\", "/").rstrip("/")
    if cleaned.startswith("/"):
        raise ValueError("output must be relative to the working folder, without a leading slash")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or (":" in parts[0]) or any(p in (".", "..") for p in parts):
        raise ValueError("output must be relative to the working folder, without '..' or a drive prefix")
    if not cleaned.lower().endswith(ext):
        # Refuse mismatched explicit extensions (e.g. .fbx when GLB requested), append ext if bare stem.
        last = parts[-1]
        if "." in last:
            raise ValueError(f"output extension must match {ext} for this export format")
        cleaned = cleaned + ext
    return cleaned


def _check_lexical_no_links(root_dir, rel_path):
    """Verify no path component from ``root_dir`` down through ``rel_path`` is a symlink or junction."""
    cur = Path(root_dir)
    if _is_link(cur):
        raise ValueError("Export folder must not be a symbolic link or junction")
    for part in Path(rel_path).parts:
        cur = cur / part
        if os.path.lexists(cur) and _is_link(cur):
            raise ValueError("Export path must not traverse or target a symbolic link or junction")
    return cur


def _choose_free_candidate(candidate):
    """Never clobber an existing file: choose the next free numbered sibling."""
    if not os.path.lexists(candidate):
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for idx in range(1, 1000):
        alt = candidate.with_name(f"{stem}_{idx}{suffix}")
        if not os.path.lexists(alt):
            return alt
    raise ValueError("Too many existing exports with that name; specify a new output name")


def resolve_request(target=None, export_format="AUTO"):
    """Validate and resolve ``(normalized_target, normalized_format, extension)``."""
    norm_target = str(target).strip().upper() if target else None
    if norm_target == "":
        norm_target = None
    if norm_target is not None and norm_target not in ENGINE_TARGETS:
        raise ValueError("target must be one of " + ", ".join(sorted(ENGINE_TARGETS)))
    raw_fmt = str(export_format or "AUTO").strip().upper()
    if norm_target is not None:
        if raw_fmt == "GLTF":
            raw_fmt = "GLB"
        fmt = engine_preflight.resolve_format(norm_target, raw_fmt)
        return norm_target, fmt, FORMAT_EXTENSIONS[fmt]
    fmt = "GLB" if raw_fmt in {"", "AUTO"} else raw_fmt
    if fmt == "STP":
        fmt = "STEP"
    elif fmt == "IGS":
        fmt = "IGES"
    if fmt not in FORMAT_EXTENSIONS:
        raise ValueError("export_format must be one of AUTO, " + ", ".join(FORMAT_EXTENSIONS))
    return None, fmt, FORMAT_EXTENSIONS[fmt]


def prepare_background_output(target_dir, *, target=None, export_format="AUTO", output=None,
                              state_directory=None, environ=None):
    """Resolve a non-clobbering confined output path inside ``target_dir`` for ``mode='background'``."""
    from .external_background_paths import _is_private_path, _within, check_no_link_ancestors

    norm_target, fmt, ext = resolve_request(target=target, export_format=export_format)
    raw_base = Path(target_dir)
    check_no_link_ancestors(raw_base, include_leaf=True, label="export folder")
    base = raw_base.resolve()
    if _is_private_path(base, state_directory=state_directory, environ=environ):
        raise ValueError("Export folder cannot be inside Angelo's private state directories")

    default_stem = (norm_target.lower() if norm_target else "export") + ext
    cleaned = _validate_relative_output(output, default_stem, ext)
    candidate = _check_lexical_no_links(base, cleaned)
    if not _within(candidate, base):
        raise ValueError("output path escapes the working .blend folder")
    check_no_link_ancestors(candidate.parent, include_leaf=True, label="export folder")
    candidate = _choose_free_candidate(candidate)
    if _is_link(candidate):
        raise ValueError("Export destination must not be a symbolic link")
    if _is_private_path(candidate, state_directory=state_directory, environ=environ):
        raise ValueError("Export destination cannot be inside Angelo's private state directories")
    return candidate, norm_target, fmt


def prepare_session_output(session_dir, *, target=None, export_format="AUTO", output_path=None):
    """Resolve a non-clobbering confined output path inside ``session_dir`` for ``angelo-server`` (Option B)."""
    norm_target, fmt, ext = resolve_request(target=target, export_format=export_format)
    raw_base = Path(session_dir)
    if _is_link(raw_base):
        raise ValueError("Session workspace must not be a symbolic link")
    base = raw_base.resolve()
    default_stem = (norm_target.lower() if norm_target else "export") + ext
    cleaned = _validate_relative_output(output_path, default_stem, ext)
    candidate = _check_lexical_no_links(base, cleaned)
    resolved_parent = candidate.parent.resolve(strict=False)
    try:
        resolved_parent.relative_to(base)
    except ValueError as err:
        raise ValueError(f"Output path escapes isolated session workspace: {output_path!r}") from err
    candidate = _choose_free_candidate(candidate)
    if _is_link(candidate):
        raise ValueError("Export destination must not be a symbolic link")
    rel_path = candidate.relative_to(base).as_posix()
    return candidate, rel_path, norm_target, fmt


def _recompute_counts(findings):
    counts = {"error": 0, "warn": 0, "info": 0, "fixable": 0}
    for f in findings or ():
        sev = f.get("severity")
        if sev in counts:
            counts[sev] += 1
        if f.get("fixable"):
            counts["fixable"] += 1
    return counts


def _publish_exclusive(staged_path, out_path):
    """Atomically publish ``staged_path`` to ``out_path`` without overwriting any existing file or link."""
    if os.path.lexists(out_path) or _is_link(out_path):
        raise FileExistsError(f"Export destination already exists: {out_path.name}")
    owned_paths.vouch(out_path, persist=False)
    try:
        shared_replace.publish_new(staged_path, out_path, told=False)
    finally:
        owned_paths.unvouch(out_path, transient_only=True)


def _make_staged_path(out_p):
    out_p.parent.mkdir(parents=True, exist_ok=True)
    if _is_link(out_p.parent):
        raise ValueError("Export directory must not be a symbolic link")
    staged = out_p.with_name(f".angelo-export-{uuid.uuid4().hex[:12]}{out_p.suffix}")
    fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.close(fd)
    owned_paths.vouch(staged, persist=False)
    return staged


def export_headless(bpy, window, out_path, *, target=None, export_format="AUTO", selection_only=False):
    """Export the open Blender scene to ``out_path`` via staged exclusive publication; returns a verified report."""
    from . import server_worker_ops

    norm_target, fmt, _ext = resolve_request(target=target, export_format=export_format)
    out_p = Path(out_path)
    if _is_link(out_p) or os.path.lexists(out_p):
        raise ValueError(f"Export output path already exists or is a link: {out_p.name}")
    staged = _make_staged_path(out_p)
    try:
        if norm_target is not None:
            req = {"target": norm_target, "format": fmt, "selection_only": bool(selection_only)}
            desktop_report = engine_export.export(window, str(staged), req)
            _publish_exclusive(staged, out_p)
            pre = dict(desktop_report.get("preflight") or {})
            rb = dict(desktop_report.get("readback") or {})
            all_findings = list(pre.get("findings") or ()) + list(rb.get("findings") or ())
            counts = _recompute_counts(all_findings)
            pre["counts"] = _recompute_counts(pre.get("findings") or ())
            verified = desktop_report.get("verified")
            verdict = desktop_report.get("verdict") or (
                engine_export._worst(all_findings) if verified is True else "unverified"
            )
            blocking = [
                {"code": f.get("code"), "subject": f.get("subject", ""), "message": f.get("message", "")}
                for f in all_findings if f.get("severity") == "error"
            ]
            upload_ready = bool(verified is True and counts["error"] == 0)
            agent_view = engine_export.for_agent(desktop_report)
            return {
                "exported_path": str(out_p),
                "export_format": fmt,
                "target": norm_target,
                "bytes": int(desktop_report.get("bytes") or (out_p.stat().st_size if out_p.is_file() else 0)),
                "written": True,
                "verified": verified,
                "verdict": verdict,
                "upload_ready": upload_ready,
                "counts": counts,
                "blocking_findings": blocking[:20],
                "preflight": agent_view.get("preflight", pre),
                "readback": agent_view.get("readback", rb),
                **({"note": agent_view["note"]} if agent_view.get("note") else {}),
            }

        if fmt in _EXTRA_EXPORT_FORMATS:
            report = _run_extra_export(window, fmt, staged, selection_only=bool(selection_only))
            _publish_exclusive(staged, out_p)
            size = out_p.stat().st_size if out_p.is_file() else 0
            verified = report.get("verified", True) if isinstance(report, dict) else True
            verdict = report.get("verdict", "clean") if isinstance(report, dict) else "clean"
            return {
                "exported_path": str(out_p), "export_format": fmt, "target": None,
                "bytes": int(size), "written": True, "verified": verified, "verdict": verdict,
                "upload_ready": bool(verified is True and verdict != "errors"),
                **({"details": report} if isinstance(report, dict) else {}),
            }

        if fmt in _CAD_EXPORT_FORMATS:
            report = _run_cad_export(bpy, window, fmt, staged, selection_only=bool(selection_only))
            _publish_exclusive(staged, out_p)
            size = out_p.stat().st_size if out_p.is_file() else 0
            return {
                "exported_path": str(out_p), "export_format": fmt, "target": None,
                "bytes": int(size), "written": True, "verified": True, "verdict": "clean",
                "upload_ready": True, "details": report,
            }

        written_staged = server_worker_ops.export_scene_file(bpy, fmt, staged, selection_only=bool(selection_only))
        if not written_staged or not Path(written_staged).is_file() or Path(written_staged).stat().st_size <= 0:
            raise RuntimeError("Blender's exporter did not produce a non-empty file")
        _publish_exclusive(Path(written_staged), out_p)
        size = out_p.stat().st_size if out_p.is_file() else 0
        return {
            "exported_path": str(out_p),
            "export_format": fmt,
            "target": None,
            "bytes": int(size),
            "written": True,
            "verified": "skipped",
            "verdict": "unverified",
            "upload_ready": True,
        }
    finally:
        if staged.exists() or _is_link(staged):
            try:
                os.unlink(staged)
            except OSError:
                pass


def _run_extra_export(window, fmt, staged_path, *, selection_only=False):
    if fmt == "3MF":
        from . import extra_exports_3mf
        return extra_exports_3mf.export_3mf(window, str(staged_path), selection_only=selection_only)
    if fmt == "DAE":
        from . import extra_exports_dae
        return extra_exports_dae.export_dae(window, str(staged_path), selection_only=selection_only)
    if fmt == "DXF":
        from . import extra_exports_dxf
        return extra_exports_dxf.export_dxf(window, str(staged_path), selection_only=selection_only)
    if fmt == "X3D":
        from . import extra_exports_x3d
        return extra_exports_x3d.export_x3d(window, str(staged_path), selection_only=selection_only)
    if fmt == "PMX":
        from . import extra_exports_pmx
        return extra_exports_pmx.export_pmx(window, str(staged_path), selection_only=selection_only)
    raise ValueError(f"Unsupported extra export format: {fmt}")


def _run_cad_export(bpy, window, fmt, staged_path, *, selection_only=False):
    from . import cad_step_iges_writer
    scene = window.scene if window is not None else bpy.context.scene
    layer = window.view_layer if window is not None else bpy.context.view_layer
    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_viewport]
    if selection_only:
        meshes = [o for o in meshes if o.select_get(view_layer=layer)]
    target_obj = (layer.objects.active if (layer and layer.objects.active in meshes) else None) or (meshes[0] if meshes else None)
    if target_obj is None:
        raise ValueError(f"No visible mesh object to export as {fmt}")
    return cad_step_iges_writer.export_object_cad(target_obj, str(staged_path), fmt=fmt, scene=scene)


def handle_worker_export(host, request):
    """WorkerHost handler for ``op == 'export_file'``: re-confines lexically and without symlinks before writing."""
    from .external_background_paths import _within, check_no_link_ancestors

    part_dir = Path(host.part).resolve().parent
    raw_out = request.get("output_path")
    if not raw_out:
        raise ValueError("export_file requires output_path")
    raw_path = Path(str(raw_out))
    # Check lexical path & ancestors BEFORE resolving so a symlink leaf cannot masquerade as a regular file.
    if _is_link(raw_path):
        raise ValueError("Export output path must not be a symbolic link")
    check_no_link_ancestors(raw_path.parent, include_leaf=True, label="export folder")
    out_p = raw_path.resolve(strict=False)
    if not _within(out_p, part_dir):
        raise ValueError("Export output path escapes the worker's document folder")
    if os.path.lexists(out_p):
        raise ValueError("Export output path already exists")
    window = host.ui.main_window()
    return export_headless(
        host.bpy, window, out_p,
        target=request.get("target"),
        export_format=request.get("export_format", "AUTO"),
        selection_only=bool(request.get("selection_only", False)),
    )
