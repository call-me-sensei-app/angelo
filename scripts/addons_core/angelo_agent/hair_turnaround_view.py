# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone Per-Angle Turnaround Comparison Engine (Blender runtime for scripts & staged verbs).

Works on ANY hair or character mesh (including scripted hair outside ``stylized_hair_spec``) with
world-registered ``Angelo_Ref_*`` planes, explicit per-angle PNGs, or auto-cropped sheets.
"""

import contextlib
import json
import os
from pathlib import Path
import stat
import tempfile

import bpy
import numpy as np

from . import (
    hair_multiview_math as mvmath,
    hair_turnaround_cycles as tcyc,
    hair_turnaround_render as trend,
    owned_paths,
    shared_replace,
)
from .hair_sculpt_spec import PANEL_TAG, WALL_TAG
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path
from .v330_asset_io_commit import ensure_parent_dirs

_LAST_COMPARE_RECEIPT = {}
DEFAULT_ANGLES = ("FRONT", "FRONT_LEFT", "LEFT", "BACK", "RIGHT")
TURNAROUND_CYCLE_ORDER = (
    "FRONT", "FRONT_LEFT", "LEFT", "BACK_LEFT", "BACK", "BACK_RIGHT", "RIGHT", "FRONT_RIGHT", "TOP",
)
SHEET_SUFFIX = "_sheet.png"
PNG_SUFFIX = ".png"
ATOMIC_TMP_PREFIX = ".angelo_ta_"
ATOMIC_TMP_SUFFIX = ".tmp"


def last_compare_receipt():
    return dict(_LAST_COMPARE_RECEIPT)


def set_compare_receipt(data):
    _LAST_COMPARE_RECEIPT.clear()
    _LAST_COMPARE_RECEIPT.update(data)


def _safe_existing_read_path(fp):
    """Guard path confinement BEFORE probing the filesystem (prevents Windows UNC SMB probes)."""
    if not fp or not str(fp).strip():
        return None
    try:
        safe = require_read_path(str(fp))
    except (RefusalError, OSError, ValueError):
        return None
    try:
        return safe if safe.is_file() else None
    except OSError:
        return None


def _load_image_rgba_u8(path_str):
    safe = require_read_path(path_str)
    img = bpy.data.images.load(str(safe), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        if w <= 0 or h <= 0:
            raise RefusalError(f"Empty turnaround image: {safe.name}", code="VALIDATION")
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return np.clip(buf.reshape((h, w, 4))[::-1] * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    finally:
        bpy.data.images.remove(img)


def _image_datablock_to_u8(img):
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        return None
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    return np.clip(buf.reshape((h, w, 4))[::-1] * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)


def discover_scene_ref_planes(scene):
    """Find turnaround reference images, paths, and world-space ``Angelo_Ref_*`` plane objects."""
    found_u8, found_paths, found_planes = {}, {}, {}
    if scene is None:
        return found_u8, found_paths, found_planes
    for prop_name in ("angelo_turnaround_refs", "angelo_ref_board_paths"):
        if prop_name in scene:
            try:
                raw = json.loads(str(scene[prop_name]))
            except (ValueError, TypeError):
                continue
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if not v:
                        continue
                    try:
                        cid, _y, _l, _t = mvmath.normalize_angle_id(k)
                    except (ValueError, TypeError):
                        continue
                    found_paths.setdefault(cid, str(v))
    for obj in scene.objects:
        if obj.type == "EMPTY" and obj.empty_display_type == "IMAGE" and obj.data is not None:
            low = obj.name.lower()
            if low.startswith("angelo_ref_"):
                try:
                    cid, _y, _l, _t = mvmath.normalize_angle_id(low[len("angelo_ref_"):])
                except ValueError:
                    continue
                arr = _image_datablock_to_u8(obj.data)
                if arr is not None:
                    found_u8[cid] = arr
                    found_planes[cid] = obj
                fp = getattr(obj.data, "filepath", "") or ""
                if fp:
                    found_paths.setdefault(cid, bpy.path.abspath(fp))
    return found_u8, found_paths, found_planes


def discover_scene_ref_images(scene):
    """Find turnaround reference images from scene ``Angelo_Ref_*`` planes or scene path properties."""
    found_u8, found_paths, _planes = discover_scene_ref_planes(scene)
    return found_u8, found_paths


def resolve_turnaround_references(
    scene, *, reference_images=None, sheet_image=None, sheet_angles=None, sheet_crops=None,
):
    """Load/crop per-angle turnaround RGBA arrays, source paths, and matching scene plane objects."""
    refs_u8, ref_paths, ref_planes = discover_scene_ref_planes(scene)
    if sheet_image and str(sheet_image).strip():
        sheet_u8 = _load_image_rgba_u8(str(sheet_image).strip())
        sh, sw, _ = sheet_u8.shape
        custom = {c["angle"]: c["rect"] for c in (sheet_crops or ())} if isinstance(sheet_crops, list) else sheet_crops
        for cid, (x0, y0, x1, y1) in mvmath.resolve_turnaround_sheet_crops(sheet_angles, sw, sh, custom_rects=custom).items():
            refs_u8[cid] = np.ascontiguousarray(sheet_u8[y0:y1, x0:x1])
            ref_paths[cid] = str(sheet_image).strip()
            ref_planes.pop(cid, None)

    if reference_images:
        items = reference_images.items() if isinstance(reference_images, dict) else (
            (e["angle"], e["image_path"]) for e in reference_images
        )
        for raw_ang, fp in items:
            if not fp:
                continue
            cid, _y, _l, _t = mvmath.normalize_angle_id(raw_ang)
            refs_u8[cid] = _load_image_rgba_u8(str(fp))
            ref_paths[cid] = str(fp)
            ref_planes.pop(cid, None)

    for cid, fp in list(ref_paths.items()):
        if cid not in refs_u8:
            safe = _safe_existing_read_path(fp)
            if safe is not None:
                try:
                    refs_u8[cid] = _load_image_rgba_u8(str(safe))
                except (RefusalError, OSError, ValueError):
                    pass
    return refs_u8, ref_paths, ref_planes


def _sample_registered_plane(emp, raw_u8, raw_mask, angle_id, center, half_ext, res):
    """Project an orthographic ``(center, half_ext, res)`` top-down grid onto an ``Angelo_Ref_*`` plane."""
    ih, iw = raw_u8.shape[:2]
    if ih <= 0 or iw <= 0:
        return None
    disp = float(getattr(emp, "empty_display_size", 1.0))
    plane_w = max(1e-5, disp * iw / max(iw, ih))
    plane_h = max(1e-5, disp * ih / max(iw, ih))
    off = getattr(emp, "empty_image_offset", (-0.5, -0.5))
    mw = np.array(emp.matrix_world, dtype=np.float64)
    loc, ex, ey = mw[:3, 3], mw[:3, 0], mw[:3, 1]
    ex2, ey2 = max(1e-8, float(np.dot(ex, ex))), max(1e-8, float(np.dot(ey, ey)))
    n_plane = np.cross(ex, ey)
    n_norm = float(np.linalg.norm(n_plane))
    if n_norm < 1e-8:
        return None
    n_plane /= n_norm

    rx, ux, tc, _ld = mvmath.angle_camera_basis(angle_id)
    r_ax = np.array(rx, dtype=np.float64)
    u_ax = np.array(ux, dtype=np.float64)
    d_ax = np.array(tc, dtype=np.float64)
    if abs(float(np.dot(n_plane, d_ax))) <= 0.30:
        return None

    r_coords = np.linspace(-float(half_ext), float(half_ext), res, dtype=np.float64)
    u_coords = np.linspace(float(half_ext), -float(half_ext), res, dtype=np.float64)
    rc, uc = np.meshgrid(r_coords, u_coords)
    c_arr = np.asarray(center, dtype=np.float64)
    base = (c_arr - loc) - float(np.dot(c_arr - loc, d_ax)) * d_ax
    rel = base[None, None, :] + rc[:, :, None] * r_ax + uc[:, :, None] * u_ax
    u_norm = ((rel @ ex) / ex2) / plane_w - float(off[0])
    v_norm = ((rel @ ey) / ey2) / plane_h - float(off[1])
    valid = (u_norm >= 0.0) & (u_norm <= 1.0) & (v_norm >= 0.0) & (v_norm <= 1.0)
    if not np.any(valid):
        return None

    ix = np.clip(np.round(u_norm * max(iw - 1, 1)).astype(np.int32), 0, iw - 1)
    iy = np.clip(np.round((1.0 - v_norm) * max(ih - 1, 1)).astype(np.int32), 0, ih - 1)
    reg_mask = np.zeros((res, res), dtype=bool)
    reg_mask[valid] = raw_mask[iy[valid], ix[valid]]

    reg_u8 = np.empty((res, res, 4), dtype=np.uint8)
    reg_u8[:, :, :3] = trend.BG_RGB
    reg_u8[:, :, 3] = 255
    sampled = raw_u8[iy[valid], ix[valid]]
    a = sampled[:, 3:4].astype(np.float32) / 255.0
    rgb = sampled[:, :3].astype(np.float32) * a + trend.BG_RGB[None, :].astype(np.float32) * (1.0 - a)
    reg_u8[valid, :3] = np.clip(rgb + 0.5, 0.0, 255.0).astype(np.uint8)
    return reg_u8, reg_mask


def _mesh_world_tris(obj, depsgraph, fallback_depsgraph=None):
    dg = depsgraph
    if dg is not None and hasattr(dg, "scene") and dg.scene is not None and obj.name not in dg.scene.objects:
        if fallback_depsgraph is not None and hasattr(fallback_depsgraph, "scene") and obj.name in fallback_depsgraph.scene.objects:
            dg = fallback_depsgraph
        else:
            dg = None
    ev = obj.evaluated_get(dg) if dg is not None else obj
    mesh = ev.to_mesh()
    try:
        mesh.calc_loop_triangles()
        n_v = len(mesh.vertices)
        if n_v == 0 or len(mesh.loop_triangles) == 0:
            return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
        verts_l = np.empty(n_v * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", verts_l)
        mw = np.array(ev.matrix_world, dtype=np.float64)
        verts_w = verts_l.reshape((n_v, 3)) @ mw[:3, :3].T + mw[:3, 3][None, :]
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("vertices", tris)
        return verts_w, tris.reshape((-1, 3))
    finally:
        ev.to_mesh_clear()


def _write_temp_file(parent_dir, data_bytes, mode=None):
    fd, tmp_name = tempfile.mkstemp(dir=str(parent_dir), prefix=ATOMIC_TMP_PREFIX, suffix=ATOMIC_TMP_SUFFIX)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data_bytes)
        if os.name != "nt":
            with contextlib.suppress(OSError):
                os.chmod(tmp_name, mode if mode is not None else 0o644)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return tmp_name


def _atomic_write_journaled(dest, data_bytes, disk_journal):
    """Refuse symlinks, preserve permissions, journal pre-existing bytes/unlink BEFORE writing, replace atomically."""
    safe_dest = Path(require_write_path(dest, forbid_symlinks=True))
    owned_paths.require_writable(safe_dest)
    existed = safe_dest.is_file()
    prev_bytes = shared_replace.read_bytes(safe_dest) if existed else None
    prev_mode = stat.S_IMODE(safe_dest.stat().st_mode) if (existed and os.name != "nt") else None
    tmp_name = _write_temp_file(safe_dest.parent, data_bytes, mode=prev_mode)

    try:
        if disk_journal is not None:
            def _rb_file(path=safe_dest, had=existed, prev=prev_bytes, pmode=prev_mode):
                if had and prev is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    rb_tmp = _write_temp_file(path.parent, prev, mode=pmode)
                    try:
                        shared_replace.replace(rb_tmp, str(path))
                    except BaseException:
                        with contextlib.suppress(OSError):
                            os.unlink(rb_tmp)
                        raise
                elif path.exists() or path.is_symlink():
                    path.unlink()
            disk_journal.append(_rb_file)
        shared_replace.replace(tmp_name, str(safe_dest))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return safe_dest


def _dedupe_angle_specs(raw_angles):
    out, seen = [], set()
    for a in raw_angles:
        spec = mvmath.normalize_angle_id(a)
        if spec[0] not in seen:
            seen.add(spec[0])
            out.append(spec)
    return out


def compare_turnaround_angles(
    scene, target_objects=None, *, context_objects=None, angles=None, reference_images=None,
    sheet_image=None, sheet_angles=None, sheet_crops=None, render_mode="FAST_CLAY", layout="BOTH",
    resolution=384, cycles_samples=16, padding_ratio=0.14, output_dir=None, prefix="turnaround",
    write_files=True, depsgraph=None, ref_scene=None, disk_journal=None, fallback_depsgraph=None,
):
    """Compare any hair/character meshes side-by-side against turnaround drawings at each angle."""
    if scene is None:
        raise RefusalError("compare_turnaround_angles requires a valid scene", code="VALIDATION")
    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    targets = [o for o in (target_objects or ()) if o is not None and o.type == "MESH"]
    if not targets:
        targets = [o for o in scene.objects if o.type == "MESH" and o.get(WALL_TAG) and not o.hide_viewport]
    if not targets:
        targets = [o for o in scene.objects if o.type == "MESH" and not o.get(PANEL_TAG) and not o.hide_viewport]
    if not targets:
        raise RefusalError("No visible MESH targets found for turnaround comparison", code="VALIDATION")

    tgt_ids = {o.session_uid for o in targets}
    ctx_objs = [o for o in (context_objects or ()) if o is not None and o.type == "MESH" and o.session_uid not in tgt_ids]
    src_ref_scene = ref_scene if ref_scene is not None else scene
    refs_u8, _ref_paths, ref_planes = resolve_turnaround_references(
        src_ref_scene, reference_images=reference_images, sheet_image=sheet_image,
        sheet_angles=sheet_angles, sheet_crops=sheet_crops,
    )
    if angles:
        angle_specs = _dedupe_angle_specs(angles)
    elif refs_u8:
        ordered = [a for a in TURNAROUND_CYCLE_ORDER if a in refs_u8]
        angle_specs = _dedupe_angle_specs(ordered + [a for a in refs_u8 if a not in ordered])
    else:
        angle_specs = _dedupe_angle_specs(DEFAULT_ANGLES)

    mesh_groups = []
    for o in ctx_objs:
        v, t = _mesh_world_tris(o, dg, fallback_depsgraph)
        if len(v) and len(t):
            mesh_groups.append({"verts": v, "tris": t, "albedo": (0.86, 0.80, 0.76), "is_target": False})
    for o in targets:
        v, t = _mesh_world_tris(o, dg, fallback_depsgraph)
        if len(v) and len(t):
            mesh_groups.append({
                "verts": v, "tris": t, "albedo": (0.42, 0.56, 0.74), "is_target": True,
                "name": o.name, "lock_id": str(o.get("angelo_hair_lock_id") or o.name),
            })
    if not mesh_groups:
        raise RefusalError("Target meshes contain zero triangles", code="VALIDATION")

    center, half_ext = trend.compute_turnaround_bounds(mesh_groups, padding_ratio=padding_ratio)
    res = max(128, min(1024, int(resolution)))
    mm_per_px = (2.0 * float(half_ext) * 1000.0) / float(max(1, res - 1))
    req_rmode = str(render_mode or "FAST_CLAY").upper()
    eff_rmode = "FAST_CLAY" if (req_rmode == "CYCLES" and not write_files) else req_rmode
    lay_mode = str(layout or "BOTH").upper()

    out_root = None
    if output_dir and write_files:
        out_root = Path(require_write_path(output_dir, forbid_symlinks=True))
        owned_paths.require_writable(out_root)
        ensure_parent_dirs(out_root, disk_journal)

    safe_prefix = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(prefix or "turnaround"))
    per_angle, pair_tiles, written_files = {}, [], []

    for cid, yaw_deg, label, _is_top in angle_specs:
        ref_raw = refs_u8.get(cid)
        has_ref = ref_raw is not None
        if eff_rmode == "CYCLES":
            model_u8, all_mask = tcyc.render_cycles_ortho_isolated(
                targets, ctx_objs, cid, center, half_ext, res, cycles_samples, tmp_parent=out_root, src_scene=scene,
            )
            model_mask = all_mask
        else:
            model_u8, tgt_mask, all_mask = trend.render_shaded_ortho_view(
                mesh_groups, cid, center, half_ext, resolution=res,
            )
            model_mask = all_mask if ctx_objs else tgt_mask

        metrics, diff_u8, display_ref, registration = None, None, ref_raw, None
        if has_ref:
            raw_mask = trend.extract_foreground_mask_u8(ref_raw)
            plane_obj = ref_planes.get(cid)
            reg_sample = (
                _sample_registered_plane(plane_obj, ref_raw, raw_mask, cid, center, half_ext, res)
                if plane_obj is not None else None
            )
            if reg_sample is not None:
                display_ref, ref_mask = reg_sample
                registration = "SCENE_REF_PLANE"
                metrics = trend.score_silhouette_masks(model_mask, ref_mask, mm_per_px)
                diff_ref_mask = ref_mask
            else:
                ref_mask = trend.fit_mask_letterbox(raw_mask, res, res)
                registration = "UNREGISTERED_CANVAS"
                aligned_mask, fit_m = trend.align_and_score_bbox_masks(model_mask, ref_mask, mm_per_px)
                metrics = {**trend.score_silhouette_masks(model_mask, ref_mask, mm_per_px), **fit_m}
                diff_ref_mask = aligned_mask
            if eff_rmode == "OUTLINE_DIFF":
                diff_u8 = trend.build_outline_diff_panel(model_u8, model_mask, diff_ref_mask)
            elif eff_rmode == "SEMANTIC_DIFF":
                from . import hair_semantic_diff as hsd
                sem_summary, diff_u8 = hsd.compute_turnaround_semantic_diff(
                    mesh_groups, cid, center, half_ext, res, diff_ref_mask, model_u8,
                )
                metrics = {**(metrics or {}), "semantic_diff": sem_summary}

        pair_u8 = trend.compose_turnaround_pair(
            display_ref, model_u8, label, metrics=metrics, diff_u8=diff_u8,
            has_reference=has_ref, registration=registration,
        )
        pair_tiles.append(pair_u8)

        pair_path = None
        if out_root is not None and lay_mode in ("BOTH", "PER_ANGLE"):
            stem = f"{safe_prefix}_{int(round(yaw_deg)):03d}_{cid.lower()}"
            dest = _atomic_write_journaled(
                out_root / (stem + PNG_SUFFIX),
                trend.encode_rgba_png(pair_u8), disk_journal,
            )
            pair_path = str(dest)
            written_files.append(pair_path)

        per_angle[cid] = {
            "label": label, "yaw_deg": round(yaw_deg, 1), "has_reference": has_ref,
            "registration": registration,
            "pair_size": [int(pair_u8.shape[1]), int(pair_u8.shape[0])], "file": pair_path, **(metrics or {}),
        }

    sheet_path = None
    if out_root is not None and pair_tiles and lay_mode in ("BOTH", "CONTACT_SHEET"):
        s_dest = _atomic_write_journaled(
            out_root / f"{safe_prefix}{SHEET_SUFFIX}",
            trend.encode_rgba_png(trend.compose_turnaround_sheet(pair_tiles)), disk_journal,
        )
        sheet_path = str(s_dest)
        written_files.append(sheet_path)

    reg_scored = [
        (cid, d["iou"], d.get("p95_mm"))
        for cid, d in per_angle.items()
        if d.get("has_reference") and d.get("registration") == "SCENE_REF_PLANE" and "iou" in d
    ]
    unreg_scored = [
        (cid, d["bbox_aligned_iou"], d.get("bbox_aligned_p95_mm"))
        for cid, d in per_angle.items()
        if d.get("has_reference") and d.get("registration") == "UNREGISTERED_CANVAS" and "bbox_aligned_iou" in d
    ]
    def _agg(rows):
        if not rows:
            return None, None, None
        has_none_p95 = any(r[2] is None for r in rows)
        return (
            round(min(r[1] for r in rows), 4),
            None if has_none_p95 else round(max(r[2] for r in rows), 2),
            min(rows, key=lambda r: r[1])[0],
        )
    reg_min_iou, reg_worst_p95, reg_worst_ang = _agg(reg_scored)
    unreg_min_iou, unreg_worst_p95, unreg_worst_ang = _agg(unreg_scored)
    if reg_scored:
        min_iou, worst_p95, worst_ang, basis = reg_min_iou, reg_worst_p95, reg_worst_ang, "SCENE_REF_PLANE"
    elif unreg_scored:
        min_iou, worst_p95, worst_ang, basis = unreg_min_iou, unreg_worst_p95, unreg_worst_ang, "UNREGISTERED_BBOX_FIT"
    else:
        min_iou, worst_p95, worst_ang, basis = None, None, None, None

    receipt = {
        "action": "hair_turnaround_compare",
        "render_mode": eff_rmode,
        "requested_render_mode": req_rmode,
        "layout": lay_mode,
        "resolution": res,
        "targets": [o.name for o in targets],
        "context_objects": [o.name for o in ctx_objs],
        "angles": list(per_angle.keys()),
        "per_angle": per_angle,
        "matched_references": len(reg_scored) + len(unreg_scored),
        "registered_references": len(reg_scored),
        "unregistered_references": len(unreg_scored),
        "min_iou_basis": basis,
        "min_iou": min_iou,
        "worst_p95_mm": worst_p95,
        "worst_angle": worst_ang,
        "registered_min_iou": reg_min_iou,
        "registered_worst_p95_mm": reg_worst_p95,
        "registered_worst_angle": reg_worst_ang,
        "unregistered_min_fit_iou": unreg_min_iou,
        "unregistered_worst_fit_p95_mm": unreg_worst_p95,
        "unregistered_worst_angle": unreg_worst_ang,
        "contact_sheet": sheet_path,
        "written_files": written_files,
        "bounds_center": [round(float(v), 4) for v in center],
        "bounds_half_extent_m": round(float(half_ext), 4),
    }
    set_compare_receipt(receipt)
    return receipt
