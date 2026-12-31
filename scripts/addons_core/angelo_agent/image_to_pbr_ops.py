# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime kernel, transactional scene-program entry & atomic PNG/ORM export for Image to PBR."""

import json
import os
from pathlib import Path
import tempfile

import bpy
import numpy as np

from . import image_to_pbr_blender as ibl, image_to_pbr_math as pmath
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .image_to_pbr_filters import encode_png_rgba, upsample_2d
from .image_to_pbr_spec import IMAGE_TO_PBR_PROP
from .pbr_bake_maps import ensure_uv_map
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path, safe_filename


def load_recipe(mat):
    """Read the persisted Image-to-PBR recipe dict from ``mat``, or None."""
    if mat is None or IMAGE_TO_PBR_PROP not in mat:
        return None
    raw = mat.get(IMAGE_TO_PBR_PROP)
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    return None


def _save_recipe(mat, recipe):
    mat[IMAGE_TO_PBR_PROP] = json.dumps(recipe)


def set_preview_channel(mat, channel):
    """Switch active viewport preview channel on ``mat`` (``FINAL`` or map key)."""
    return ibl.set_preview_channel(mat, channel)


def get_preview_channel(mat):
    """Return active viewport preview channel on ``mat``."""
    return ibl.get_preview_channel(mat)


def update_live_shader_params(mat, params):
    """Apply instant shader-node-only tweaks (UV tiling, displacement/POM depth, normal ratio)."""
    changed = ibl.update_live_shader_params(mat, params)
    if changed and mat is not None:
        rec = load_recipe(mat)
        if rec is not None:
            r_params = dict(rec.get("params") or {})
            r_res = dict(rec.get("resolved") or {})
            for k in ("uv_scale", "displacement_scale"):
                if k in params and params[k] is not None:
                    r_params[k] = params[k]
                    r_res[k] = params[k]
            rec["params"], rec["resolved"] = r_params, r_res
            _save_recipe(mat, rec)
    return changed


def _validate_target_and_slot(obj, slot_idx, *, stage=None):
    """Validate mesh, library/override locks, Edit Mode, and slot_index UP FRONT before allocating anything."""
    if obj is None or obj.type != "MESH":
        raise RefusalError("Image to PBR requires a mesh object", code="VALIDATION")
    if (obj.library is not None or getattr(obj, "override_library", None) is not None
            or obj.data is None or obj.data.library is not None
            or getattr(obj.data, "override_library", None) is not None):
        raise RefusalError("Cannot modify a linked or library-overridden object or mesh", code="READ_ONLY")
    if stage is None and (getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False)):
        raise RefusalError("Switch to Object Mode before generating a PBR material", code="VALIDATION")
    if slot_idx < -1 or slot_idx >= 32:
        raise RefusalError("Material slot index out of range", code="VALIDATION")
    if slot_idx >= 0 and slot_idx > len(obj.data.materials):
        raise RefusalError("Material slot index out of range", code="VALIDATION")


def run_image_to_pbr(obj, params, *, stage=None):
    """Generate a full 5-map (+optional Metallic) PBR material from one photo on ``obj``."""
    p = dict(params or {})
    op = str(p.get("operation") or "GENERATE").upper()
    slot_idx = int(p.get("slot_index", -1))

    if op == "INSPECT":
        if obj is None or obj.type != "MESH":
            raise RefusalError("Image to PBR requires a mesh object", code="VALIDATION")
        active_mat = obj.material_slots[slot_idx].material if 0 <= slot_idx < len(obj.material_slots) else obj.active_material
        rec = load_recipe(active_mat)
        if rec is None:
            raise RefusalError("Active material was not created by Image to PBR", code="VALIDATION")
        return {
            "material": active_mat.name,
            "recipe": rec,
            "maps": rec.get("maps", {}),
            "preview_channel": ibl.get_preview_channel(active_mat),
        }

    _validate_target_and_slot(obj, slot_idx, stage=stage)
    active_mat = obj.material_slots[slot_idx].material if 0 <= slot_idx < len(obj.material_slots) else obj.active_material

    is_retune = op == "RETUNE"
    if is_retune:
        rec = load_recipe(active_mat)
        if rec is None:
            raise RefusalError("RETUNE requires an existing Image to PBR material on the target mesh", code="VALIDATION")
        merged = dict(rec.get("params") or {})
        for k, v in p.items():
            if v is not None and k != "operation":
                merged[k] = v
        p = merged

    # Ensure UV map cleanly (never mutate a shared multi-user mesh silently if it already has UVs).
    if bool(p.get("auto_uv", True)) and not obj.data.uv_layers:
        ensure_uv_map(obj)
    uv_name = obj.data.uv_layers.active.name if obj.data.uv_layers and obj.data.uv_layers.active else ""

    # Always enforce v300_path_guard.require_read_path (never bypassed by workspace_root).
    raw_fp = str(p.get("filepath") or "").strip()
    if raw_fp:
        ws = str(p.get("workspace_root") or "").strip()
        if ws:
            from .v330_domain_nodes_scene_spec import validate_workspace_path
            raw_fp = validate_workspace_path(raw_fp, ws)
        p["filepath"] = str(require_read_path(raw_fp, forbid_symlinks=True))
    p.pop("workspace_root", None)

    # Only allow source-image reuse on RETUNE with an exclusively owned material (prevents cross-material clobber!).
    allow_reuse = is_retune and stage is None and active_mat is not None and active_mat.users <= 1
    rgba_src, is_linear, stem, src_meta = ibl.resolve_source_image(
        p, existing_mat=(active_mat if is_retune else None),
        allow_reuse=allow_reuse, recipe_loader=load_recipe, stage=stage,
    )
    res = pmath.generate_pbr_maps(rgba_src, p, is_linear=is_linear, bottom_up=True)
    cfg = res["resolved_params"]

    mat_name = (p.get("material_name") or "").strip() or (active_mat.name if (is_retune and active_mat is not None and stage is None) else f"{stem}_PBR")
    mat, reuse_from = ibl.acquire_material(
        obj, mat_name, slot_idx, recipe_loader=load_recipe, stage=stage, allow_retune_active=is_retune,
    )
    if stage is not None and mat is not None:
        from .node_edit_spec import EDITED, MODE
        from .program_object_clones import MATERIAL_SOURCE
        src_uid = int(mat[MATERIAL_SOURCE]) if MATERIAL_SOURCE in mat.keys() else (
            int(active_mat[MATERIAL_SOURCE]) if (is_retune and active_mat is not None and MATERIAL_SOURCE in active_mat.keys()) else None
        )
        if MATERIAL_SOURCE in mat.keys():
            del mat[MATERIAL_SOURCE]
        if is_retune and src_uid is not None and mat == active_mat:
            mat[EDITED] = src_uid
            mat[MODE] = "ASSIGN"

    # Capture old owned resources & detach old POM groups BEFORE writing images so HEIGHT reuse & orphan cleanup work!
    old_imgs, old_pom_grps = ibl.collect_owned_resources(reuse_from)
    ibl.detach_owned_pom_groups(reuse_from, stage=stage)

    pack = bool(cfg["pack_images"])
    base_prefix = safe_filename(mat.name, fallback=stem, max_len=36)
    imgs = {
        "BASE_COLOR": ibl.write_blender_image(
            f"{base_prefix}_BaseColor", res["base_color"], non_color=False, float_buffer=False,
            pack=pack, stage=stage, owned_img=ibl.find_owned_image(reuse_from, "BASE_COLOR"),
        ),
        "ROUGHNESS": ibl.write_blender_image(
            f"{base_prefix}_Roughness", res["roughness"], non_color=True, float_buffer=False,
            pack=pack, stage=stage, owned_img=ibl.find_owned_image(reuse_from, "ROUGHNESS"),
        ),
        "NORMAL": ibl.write_blender_image(
            f"{base_prefix}_Normal", res["normal"], non_color=True, float_buffer=True,
            pack=pack, stage=stage, owned_img=ibl.find_owned_image(reuse_from, "NORMAL"),
        ),
        "HEIGHT": ibl.write_blender_image(
            f"{base_prefix}_Height", res["height"], non_color=True, float_buffer=True,
            pack=pack, stage=stage, owned_img=ibl.find_owned_image(reuse_from, "HEIGHT"),
        ),
        "AO": ibl.write_blender_image(
            f"{base_prefix}_AO", res["ao"], non_color=True, float_buffer=False,
            pack=pack, stage=stage, owned_img=ibl.find_owned_image(reuse_from, "AO"),
        ),
        "METALLIC": (
            ibl.write_blender_image(
                f"{base_prefix}_Metallic", res["metallic"], non_color=True, float_buffer=False,
                pack=pack, stage=stage, owned_img=ibl.find_owned_image(reuse_from, "METALLIC"),
            )
            if res["metallic"] is not None else None
        ),
        "SOURCE": bpy.data.images.get(src_meta.get("source_image") or ""),
        "_has_alpha": bool(float(np.min(res["base_color"][..., 3])) < 0.995),
    }

    pom_grp = ibl.build_pbr_shader_tree(mat, imgs, cfg, uv_map=uv_name, stage=stage)
    detail_info = None
    if float(cfg.get("detail_grain_strength", 0.0)) > 1e-4:
        from .image_to_pbr_detail import attach_detail_grain_overlay
        detail_info = attach_detail_grain_overlay(
            mat,
            surface_type=res["diagnostics"]["detected_surface"],
            detail_scale=cfg["detail_grain_scale"],
            detail_strength=cfg["detail_grain_strength"],
        )
    toksvig_summary = None
    if cfg.get("toksvig_mips"):
        from .image_to_pbr_detail import generate_toksvig_mipmap_pyramid
        mips = generate_toksvig_mipmap_pyramid(res["base_color"], res["normal"], res["roughness"])
        toksvig_summary = {
            "levels": len(mips),
            "base_rough_mean": round(float(mips[0]["roughness"].mean()), 4),
            "top_rough_mean": round(float(mips[-1]["roughness"].mean()), 4),
        }
    contour_summary = None
    if cfg.get("trace_contours"):
        from .image_to_pbr_detail import trace_tile_contours
        tr = trace_tile_contours(res["base_color"], res["height"])
        contour_summary = {"stone_count": tr["stone_count"], "rays": tr["rays"], "coverage": tr["coverage"]}
    keep_imgs = [imgs[k] for k in ("BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO", "METALLIC", "SOURCE") if imgs.get(k) is not None]
    ibl.cleanup_orphaned_resources(old_imgs, old_pom_grps, keep_imgs, keep_pom_grp=pom_grp, stage=stage)

    used_slot = ibl.assign_material_slot(obj, mat, slot_idx)
    map_names = {
        k: imgs[k].name for k in ("BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO", "METALLIC")
        if imgs.get(k) is not None
    }
    # Exclude filepath/image_name from rec["params"] so RETUNE reuses the packed I2PBR_SOURCE image cleanly!
    stored_params = {k: v for k, v in p.items() if k not in ("operation", "workspace_root", "filepath", "image_name")}
    recipe = {
        "version": 1,
        "source_image": src_meta.get("source_image", ""),
        "source_filepath": src_meta.get("source_filepath", ""),
        "params": stored_params,
        "resolved": cfg,
        "diagnostics": res["diagnostics"],
        "maps": map_names,
    }
    _save_recipe(mat, recipe)
    out_receipt = {
        "material": mat.name,
        "slot_index": used_slot,
        "maps": map_names,
        "surface_type": res["diagnostics"]["detected_surface"],
        "displacement_mode": cfg["displacement_mode"],
        "diagnostics": res["diagnostics"],
    }
    if detail_info is not None:
        out_receipt["detail_grain"] = detail_info
    if toksvig_summary is not None:
        out_receipt["toksvig_mips"] = toksvig_summary
    if contour_summary is not None:
        out_receipt["trace_contours"] = contour_summary
    return out_receipt


def _atomic_write_bytes(dest_path, payload, *, overwrite=True):
    """Write ``payload`` atomically via same-dir temp file + ``os.replace``, refusing symlinks."""
    dest = require_write_path(str(dest_path), forbid_symlinks=True)
    if not overwrite and dest.exists():
        raise RefusalError(f"Output file already exists: {dest.name}", code="VALIDATION")
    fd, tmp_name = tempfile.mkstemp(prefix=".i2pbr_", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
        from . import shared_replace
        shared_replace.replace(tmp_name, dest)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest


def export_pbr_maps(mat, output_dir, *, pack_orm=True, high_bit_depth=True, overwrite=True):
    """Export all generated PBR maps (plus optional ORM packed texture) from ``mat`` atomically to PNG."""
    rec = load_recipe(mat)
    if rec is None:
        raise RefusalError("Active material was not created by Image to PBR", code="VALIDATION")
    out_dir = require_write_path(output_dir, forbid_symlinks=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_filename(mat.name, fallback="PhotoPBR")
    written = {}
    orm_chans = {}  # Single-channel only -> 8x lower peak RAM at 4K!

    suffix_map = (
        ("BASE_COLOR", "BaseColor", 8),
        ("ROUGHNESS", "Roughness", 8),
        ("NORMAL", "Normal", 16 if high_bit_depth else 8),
        ("HEIGHT", "Height", 16 if high_bit_depth else 8),
        ("AO", "AO", 8),
        ("METALLIC", "Metallic", 8),
    )
    for key, suffix, bd in suffix_map:
        # Resolve via tagged node first (immune to image renames), fall back to rec["maps"].
        img = ibl.find_slot_image(mat, key)
        if img is None:
            img_name = (rec.get("maps") or {}).get(key)
            img = bpy.data.images.get(img_name) if img_name else None
        if img is None or img.size[0] <= 0 or img.size[1] <= 0:
            continue
        arr, _ = ibl.read_blender_image_rgba(img)
        if key in ("AO", "ROUGHNESS", "METALLIC"):
            orm_chans[key] = arr[..., 0].copy()
        dest = _atomic_write_bytes(
            out_dir / f"{stem}_{suffix}.png",
            encode_png_rgba(arr, flip_y=True, bit_depth=bd),
            overwrite=overwrite,
        )
        written[key] = str(dest)

    if pack_orm and "AO" in orm_chans and "ROUGHNESS" in orm_chans:
        h, w = orm_chans["AO"].shape[:2]
        rough = orm_chans["ROUGHNESS"]
        if rough.shape != (h, w):
            rough = upsample_2d(rough, h, w)
        metal = orm_chans.get("METALLIC")
        if metal is not None and metal.shape != (h, w):
            metal = upsample_2d(metal, h, w)
        orm = np.ones((h, w, 4), dtype=np.float32)
        orm[..., 0] = orm_chans["AO"]
        orm[..., 1] = rough
        orm[..., 2] = metal if metal is not None else 0.0
        dest_orm = _atomic_write_bytes(
            out_dir / f"{stem}_ORM.png",
            encode_png_rgba(orm, flip_y=True, bit_depth=8),
            overwrite=overwrite,
        )
        written["ORM"] = str(dest_orm)

    return {"output_dir": str(out_dir), "files": written, "count": len(written)}


def apply_photo_drop_pbr(obj, filepath):
    """1-click Photo Drop handler: turn dropped photo into a complete 5-map PBR material on ``obj``."""
    return run_image_to_pbr(obj, {
        "operation": "GENERATE",
        "filepath": str(filepath),
        "surface_type": "AUTO",
        "resolution": 1024,
        "displacement_mode": "DISPLACEMENT",
        "auto_uv": True,
        "pack_images": True,
    })


def apply_image_to_pbr(context, obj, operation):
    """Transactional ``angelo_scene_program`` kernel for ``image_to_pbr``."""
    is_inspect = str(operation["parameters"].get("operation") or "").upper() == "INSPECT"
    _mesh(context, obj, readonly=is_inspect)
    receipt = run_image_to_pbr(obj, operation["parameters"], stage=context)
    if not is_inspect:
        _update_stage(context)
    return _readback(obj, operation, target_read_only=is_inspect, image_to_pbr=receipt)
