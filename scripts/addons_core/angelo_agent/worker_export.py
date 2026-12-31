# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless scene export for ``--background`` workers (Option A) and ``angelo-server`` sessions (Option B)."""

import os
import unicodedata
import uuid
from pathlib import Path

from . import engine_export, engine_preflight, engine_roblox_rules, engine_rules, job_spec, owned_paths, shared_replace

ENGINE_TARGETS = frozenset(target for target in engine_rules.TARGETS if target != "WEB")
FORMAT_EXTENSIONS = {
    "GLB": ".glb", "GLTF": ".glb", "FBX": ".fbx", "USD": ".usdc", "USDC": ".usdc", "USDA": ".usda", "USDZ": ".usdz",
    "OBJ": ".obj", "ABC": ".abc", "STL": ".stl", "PLY": ".ply", "3MF": ".3mf", "DAE": ".dae", "DXF": ".dxf",
    "X3D": ".x3d", "PMX": ".pmx", "STEP": ".step", "IGES": ".iges", "3DM": ".3dm", "BLEND": ".blend",
    "VRM": ".vrm", "VRM0": ".vrm", "VRMA": ".vrma",
}
_EXTRA_EXPORT_FORMATS = frozenset({"3MF", "DAE", "DXF", "X3D", "PMX", "VRM", "VRM0", "VRMA"})
_CAD_EXPORT_FORMATS = frozenset({"STEP", "IGES", "3DM"})
_MAX_GLB_JSON_BYTES = 16 * 1024 * 1024
_WINDOWS_RESERVED = job_spec._WINDOWS_DEVICES | frozenset({"CONIN$", "CONOUT$", "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"})


def _check_windows_segment(part, label="output"):
    """Reject Windows reserved device names and trailing dots/spaces identically across macOS, Windows, and Linux."""
    if part.endswith((".", " ")):
        raise ValueError(f"{label} segment {part!r} must not end with a dot or space")
    if part.split(".", 1)[0].rstrip(" .").upper() in _WINDOWS_RESERVED:
        raise ValueError(f"{label} segment {part!r} uses a reserved device name")


def _analyze_export_modifiers_and_shape_keys(bpy, fmt, *, selection_only=False):
    """Per-format shape-key modifier policy: returns ``(apply_modifiers, real_sk_objs, all_non_arm_mods)``.

    glTF drops morph targets on any modifier (incl. Armature); FBX preserves morph targets on Armature-only meshes.
    Only meshes with >1 key blocks (real morph targets, never a lone Basis key) trigger disabling modifier apply.
    """
    scene = getattr(getattr(bpy, "context", None), "scene", None)
    real_sk_objs, all_non_arm_mods, needs_disable = [], [], False
    fmt_u = str(fmt or "").upper()
    from .engine_export_state import is_camera_flatten_modifier
    for obj in getattr(scene, "objects", None) or ():
        if getattr(obj, "type", None) != "MESH" or (selection_only and hasattr(obj, "select_get") and not obj.select_get()):
            continue
        mods = [
            m for m in (getattr(obj, "modifiers", None) or ())
            if getattr(m, "show_render", True) and not is_camera_flatten_modifier(m)
        ]
        non_arm = [m.name for m in mods if getattr(m, "type", "") != "ARMATURE"]
        if non_arm:
            all_non_arm_mods.append({"object": obj.name, "modifiers": non_arm})
        blocks = getattr(getattr(getattr(obj, "data", None), "shape_keys", None), "key_blocks", None)
        if blocks and len(blocks) > 1:
            real_sk_objs.append(obj.name)
            if (fmt_u in {"GLB", "GLTF"} and mods) or (fmt_u == "FBX" and non_arm):
                needs_disable = True
    return (not needs_disable), real_sk_objs, all_non_arm_mods


def _append_shape_key_warning(apply_modifiers, sk_objs, all_non_arm_mods, flag_name, warnings_out):
    if warnings_out is not None and not apply_modifiers and all_non_arm_mods:
        skipped = ", ".join(item["object"] for item in all_non_arm_mods[:16])
        warnings_out.append({
            "code": "MODIFIERS_SKIPPED_TO_PRESERVE_SHAPE_KEYS",
            "message": f"Disabled {flag_name} to preserve shape keys on {', '.join(sk_objs[:8])}; skipped modifiers on: {skipped}",
            "shape_key_objects": sk_objs[:16], "objects": all_non_arm_mods[:16],
        })


def _same_file_or_path(path_a, path_b):
    """Cross-platform identity check catching macOS APFS case-insensitivity and NFC/NFD variants."""
    pa, pb = Path(path_a), Path(path_b)
    try:
        if os.path.lexists(pa) and os.path.lexists(pb) and os.path.samefile(pa, pb):
            return True
    except OSError:
        pass
    na = unicodedata.normalize("NFC", os.path.normcase(str(pa.resolve(strict=False))))
    nb = unicodedata.normalize("NFC", os.path.normcase(str(pb.resolve(strict=False))))
    return na == nb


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
    if raw.startswith(("/", "\\")) or "://" in raw:
        raise ValueError("output must be relative to the working folder, without a leading slash or UNC prefix")
    cleaned = raw.replace("\\", "/").rstrip("/")
    if ":" in cleaned:
        raise ValueError("output must not contain ':' (drive prefixes or NTFS alternate data streams)")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError("output must be relative to the working folder, without '..' or a drive prefix")
    for part in parts:
        _check_windows_segment(part, label="output")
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
        if raw_fmt in {"VRM", "VRM0", "VRMA"}:
            return norm_target, raw_fmt, FORMAT_EXTENSIONS[raw_fmt]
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
                              overwrite=False, state_directory=None, environ=None):
    """Resolve a confined output path inside ``target_dir`` for ``mode='background'``."""
    from .external_background_paths import _is_private_path, _within, check_no_link_ancestors

    norm_target, fmt, ext = resolve_request(target=target, export_format=export_format)
    raw_base = Path(target_dir)
    check_no_link_ancestors(raw_base, include_leaf=True, label="export folder")
    base = raw_base.resolve()
    if _is_private_path(base, state_directory=state_directory, environ=environ):
        raise ValueError("Export folder cannot be inside Angelo's private state directories")

    default_stem = (norm_target.lower() if norm_target else "export") + ext
    from .headless_worker_helpers import normalize_confined_output
    cleaned = _validate_relative_output(normalize_confined_output(base, output), default_stem, ext)
    candidate = _check_lexical_no_links(base, cleaned)
    if not _within(candidate, base):
        raise ValueError("output path escapes the working .blend folder")
    check_no_link_ancestors(candidate.parent, include_leaf=True, label="export folder")
    if overwrite:
        if _is_link(candidate):
            raise ValueError("Export destination must not be a symbolic link")
        if candidate.exists() and candidate.is_dir():
            raise ValueError("Export destination must be a file path, not a directory")
    else:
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


def _publish_output(staged_path, out_path, *, overwrite=False):
    """Atomically publish ``staged_path`` to ``out_path`` (exclusive by default; atomic replace when ``overwrite``)."""
    if _is_link(out_path):
        raise ValueError(f"Export destination must not be a symbolic link: {out_path.name}")
    if out_path.exists() and out_path.is_dir():
        raise ValueError(f"Export destination is a directory: {out_path.name}")
    if not overwrite:
        _publish_exclusive(staged_path, out_path)
        return
    owned_paths.vouch(out_path, persist=False)
    try:
        shared_replace.replace(staged_path, out_path, told=False)
    finally:
        owned_paths.unvouch(out_path, transient_only=True)


def _verify_raw_export(out_p, fmt, *, expected_shape_keys=0):
    """Bounded structural readback for raw GLB exports (never loads the binary buffer; reports ``'structural'``)."""
    import json
    import struct
    if fmt not in {"GLB", "GLTF"}:
        return "skipped", "unverified", False, None
    try:
        file_size = out_p.stat().st_size
        with shared_replace.open_file(out_p, nofollow=True) as fh:
            head = fh.read(20)
            if len(head) < 20 or head[:4] != b"glTF":
                return "structural", "errors", False, {"error": "Invalid GLB header magic"}
            version, total_len = struct.unpack_from("<II", head, 4)
            if version != 2 or total_len < 20 or total_len > file_size:
                return "structural", "errors", False, {"error": f"Invalid GLB version/length ({version}, {total_len})"}
            chunk_len, chunk_type = struct.unpack_from("<II", head, 12)
            if chunk_type != 0x4E4F534A or 20 + chunk_len > total_len:
                return "structural", "errors", False, {"error": "Missing or truncated GLB JSON chunk"}
            if chunk_len > _MAX_GLB_JSON_BYTES:
                return "structural", "errors", False, {"error": f"GLB JSON chunk exceeds {_MAX_GLB_JSON_BYTES} bytes"}
            json_bytes = fh.read(chunk_len)
        if len(json_bytes) != chunk_len:
            return "structural", "errors", False, {"error": "Truncated GLB JSON chunk"}
        doc = json.loads(json_bytes.decode("utf-8"))
        meshes, accessors = doc.get("meshes") or [], doc.get("accessors") or []
        primitives, morph_targets, verts, tris = 0, 0, 0, 0
        bmin, bmax = [float("inf")] * 3, [float("-inf")] * 3
        for m in meshes:
            if not isinstance(m, dict): continue
            for p in (m.get("primitives") or ()):
                if not isinstance(p, dict): continue
                primitives += 1
                morph_targets += len(p.get("targets") or ())
                pi = (p.get("attributes") or {}).get("POSITION")
                if isinstance(pi, int) and 0 <= pi < len(accessors) and isinstance(accessors[pi], dict):
                    acc = accessors[pi]
                    vc = int(acc.get("count") or 0)
                    verts += vc
                    amin, amax = acc.get("min"), acc.get("max")
                    if isinstance(amin, list) and len(amin) == 3 and isinstance(amax, list) and len(amax) == 3:
                        for i in range(3):
                            bmin[i], bmax[i] = min(bmin[i], float(amin[i])), max(bmax[i], float(amax[i]))
                else:
                    vc = 0
                ii = p.get("indices")
                if isinstance(ii, int) and 0 <= ii < len(accessors) and isinstance(accessors[ii], dict):
                    tris += int(accessors[ii].get("count") or 0) // 3
                elif p.get("mode", 4) == 4:
                    tris += vc // 3
        nodes, skins, animations = len(doc.get("nodes") or ()), len(doc.get("skins") or ()), len(doc.get("animations") or ())
        mats = doc.get("materials") or ()
        readback = {
            "meshes": len(meshes), "primitives": primitives, "vertices": verts, "triangles": tris,
            "morph_targets": morph_targets, "nodes": nodes, "materials": len(mats), "skins": skins, "animations": animations,
        }
        mat_names = [str(m.get("name")) for m in mats[:16] if isinstance(m, dict) and m.get("name")]
        if mat_names:
            readback["material_names"] = mat_names
        if bmin[0] <= bmax[0]:
            readback["bounds_min"] = [round(x, 4) for x in bmin]
            readback["bounds_max"] = [round(x, 4) for x in bmax]
            readback["dimensions"] = [round(bmax[i] - bmin[i], 4) for i in range(3)]
        if primitives <= 0:
            if nodes > 0 or skins > 0 or animations > 0:
                readback["warning"] = "Exported GLB contains no mesh primitives (nodes/rig/animations only)"
                return "structural", "warnings", True, readback
            readback["error"] = "Exported GLB contains no meshes, nodes, skins, or animations"
            return "structural", "errors", False, readback
        if expected_shape_keys > 0 and morph_targets == 0:
            readback["warning"] = "Source scene had shape keys, but exported GLB contains 0 morph targets"
            return "structural", "warnings", True, readback
        return "structural", "clean", True, readback
    except Exception as exc:  # noqa: BLE001
        return "structural", "errors", False, {"error": f"GLB structural readback failed: {exc}"}


def export_headless(bpy, window, out_path, *, target=None, export_format="AUTO", selection_only=False, overwrite=False):
    """Export the open Blender scene to ``out_path`` via staged atomic publication; returns an honest report."""
    from . import server_worker_ops

    norm_target, fmt, _ext = resolve_request(target=target, export_format=export_format)
    out_p = Path(out_path)
    if _is_link(out_p) or (not overwrite and os.path.lexists(out_p)):
        raise ValueError(f"Export output path already exists or is a link: {out_p.name}")
    if overwrite and out_p.exists() and out_p.is_dir():
        raise ValueError(f"Export output path is a directory: {out_p.name}")
    staged = _make_staged_path(out_p)
    try:
        if norm_target is not None:
            req = {"target": norm_target, "format": fmt, "selection_only": bool(selection_only)}
            desktop_report = engine_export.export(window, str(staged), req)
            _publish_output(staged, out_p, overwrite=overwrite)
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
            _publish_output(staged, out_p, overwrite=overwrite)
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
            _publish_output(staged, out_p, overwrite=overwrite)
            size = out_p.stat().st_size if out_p.is_file() else 0
            return {
                "exported_path": str(out_p), "export_format": fmt, "target": None,
                "bytes": int(size), "written": True, "verified": True, "verdict": "clean",
                "upload_ready": True, "details": report,
            }

        export_warnings = []
        sk_objs = (
            _analyze_export_modifiers_and_shape_keys(bpy, fmt, selection_only=bool(selection_only))[1]
            if bpy is not None else []
        )
        written_staged = server_worker_ops.export_scene_file(
            bpy, fmt, staged, selection_only=bool(selection_only), warnings_out=export_warnings,
        )
        if not written_staged or not Path(written_staged).is_file() or Path(written_staged).stat().st_size <= 0:
            raise RuntimeError("Blender's exporter did not produce a non-empty file")
        _publish_output(Path(written_staged), out_p, overwrite=overwrite)
        size = out_p.stat().st_size if out_p.is_file() else 0
        verified, verdict, upload_ready, readback = _verify_raw_export(out_p, fmt, expected_shape_keys=len(sk_objs))
        return {
            "exported_path": str(out_p),
            "export_format": fmt,
            "target": None,
            "bytes": int(size),
            "written": True,
            "verified": verified,
            "verdict": verdict,
            "upload_ready": upload_ready,
            **({"readback": readback} if readback is not None else {}),
            **({"warnings": export_warnings} if export_warnings else {}),
        }
    finally:
        if staged.exists() or _is_link(staged):
            try:
                os.unlink(staged)
            except OSError:
                pass


def _run_extra_export(window, fmt, staged_path, *, selection_only=False):
    if fmt == "3MF": from . import extra_exports_3mf; return extra_exports_3mf.export_3mf(window, str(staged_path), selection_only=selection_only)
    if fmt == "DAE": from . import extra_exports_dae; return extra_exports_dae.export_dae(window, str(staged_path), selection_only=selection_only)
    if fmt == "DXF": from . import extra_exports_dxf; return extra_exports_dxf.export_dxf(window, str(staged_path), selection_only=selection_only)
    if fmt == "X3D": from . import extra_exports_x3d; return extra_exports_x3d.export_x3d(window, str(staged_path), selection_only=selection_only)
    if fmt == "PMX": from . import extra_exports_pmx; return extra_exports_pmx.export_pmx(window, str(staged_path), selection_only=selection_only)
    if fmt in ("VRM", "VRM0"):
        from . import vrm_export
        return vrm_export.export_vrm(window, str(staged_path), spec_version=("1.0" if fmt == "VRM" else "0.0"), selection_only=selection_only)
    if fmt == "VRMA":
        from . import vrm_export
        return vrm_export.export_vrma(window, str(staged_path))
    raise ValueError(f"Unsupported extra export format: {fmt}")


def _run_cad_export(bpy, window, fmt, staged_path, *, selection_only=False):
    from . import cad_step_iges_writer
    scene = window.scene if window is not None else bpy.context.scene
    layer = window.view_layer if window is not None else bpy.context.view_layer
    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_viewport]
    if selection_only: meshes = [o for o in meshes if o.select_get(view_layer=layer)]
    target_obj = (layer.objects.active if (layer and layer.objects.active in meshes) else None) or (meshes[0] if meshes else None)
    if target_obj is None: raise ValueError(f"No visible mesh object to export as {fmt}")
    return cad_step_iges_writer.export_object_cad(target_obj, str(staged_path), fmt=fmt, scene=scene)


def handle_worker_export(host, request):
    """WorkerHost handler for ``op == 'export_file'``: re-confines lexically and without symlinks before writing."""
    from .external_background_paths import _within, check_no_link_ancestors

    part_path = Path(host.part).resolve()
    part_dir = part_path.parent
    raw_out = request.get("output_path")
    if not raw_out:
        raise ValueError("export_file requires output_path")
    overwrite = bool(request.get("overwrite", False))
    raw_path = Path(str(raw_out))
    # Check lexical path & ancestors BEFORE resolving so a symlink leaf cannot masquerade as a regular file.
    if _is_link(raw_path):
        raise ValueError("Export output path must not be a symbolic link")
    check_no_link_ancestors(raw_path.parent, include_leaf=True, label="export folder")
    out_p = raw_path.resolve(strict=False)
    if not _within(out_p, part_dir):
        raise ValueError("Export output path escapes the worker's document folder")
    if _same_file_or_path(out_p, part_path):
        raise ValueError("Export output path must not overwrite the open working .blend file")
    for lib in getattr(getattr(host.bpy, "data", None), "libraries", ()) or ():
        lib_fp = getattr(lib, "filepath", "") or ""
        if lib_fp:
            abspath = getattr(getattr(host.bpy, "path", None), "abspath", None)
            abs_lib = abspath(lib_fp) if callable(abspath) else lib_fp
            if abs_lib and _same_file_or_path(out_p, abs_lib):
                raise ValueError("Export output path must not overwrite a linked library .blend file")
    if not overwrite and os.path.lexists(out_p):
        raise ValueError("Export output path already exists")
    if overwrite and out_p.exists() and out_p.is_dir():
        raise ValueError("Export output path must be a file path, not a directory")
    window = host.ui.main_window()
    return export_headless(
        host.bpy, window, out_p,
        target=request.get("target"),
        export_format=request.get("export_format", "AUTO"),
        selection_only=bool(request.get("selection_only", False)),
        overwrite=overwrite,
    )
