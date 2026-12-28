# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime kernel for Angelo v4.0.0 Photo Peel Studio (swatch palette, dispatch & scene guards)."""

import json

import bpy
import numpy as np

from ... import image_to_pbr_blender as ibl, image_to_pbr_math as pmath
from ...image_to_pbr_ops import _save_recipe
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_read_path, safe_filename
from . import ai_enhance, ops_ai_clean, ops_atlas, ops_paint
from .spec import PHOTO_PEEL_SCENE_PROP, normalize_seamless_mode

PAINT_META_PROP = ops_paint.PAINT_META_PROP
PEEL_UV_NAME = ops_paint.PEEL_UV_NAME
read_face_swatches = ops_paint.read_face_swatches
_extract_world_mesh_data = ops_paint.extract_world_mesh_data


def load_palette(scene):
    """Read the scene's Photo Peel swatch palette dict."""
    if scene is None or PHOTO_PEEL_SCENE_PROP not in scene:
        return {"version": 1, "active_swatch": "", "swatches": {}}
    raw = scene.get(PHOTO_PEEL_SCENE_PROP)
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("swatches"), dict):
                data.setdefault("version", 1)
                data.setdefault("active_swatch", "")
                return data
        except ValueError:
            pass
    return {"version": 1, "active_swatch": "", "swatches": {}}


def save_palette(scene, palette):
    if scene is not None:
        scene[PHOTO_PEEL_SCENE_PROP] = json.dumps(palette)


def _require_editable_mesh(obj, *, allow_edit_mode=False):
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError("Photo Peel requires a mesh object", code="VALIDATION")
    if (obj.library is not None or getattr(obj, "override_library", None) is not None
            or obj.data.library is not None or getattr(obj.data, "override_library", None) is not None):
        raise RefusalError("Cannot modify a linked or library-overridden object or mesh", code="READ_ONLY")
    if not allow_edit_mode and (getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False)):
        raise RefusalError("Switch to Object Mode before painting or baking surfaces", code="VALIDATION")
    real_users = obj.data.users - int(getattr(obj.data, "use_fake_user", False))
    if real_users > 1:
        raise RefusalError(
            f"Mesh data '{obj.data.name}' is shared by {real_users} objects; make single-user before painting or baking",
            code="VALIDATION",
        )


def _resolve_target_object(context, target_name, *, require_explicit=False):
    scene = getattr(context, "scene", None) or getattr(bpy.context, "scene", None)
    if target_name:
        obj = scene.objects.get(target_name) if scene is not None else bpy.data.objects.get(target_name)
        if obj is None:
            raise RefusalError(f"Target object '{target_name}' not found in active scene", code="STALE_DEPENDENCY")
        return obj
    if require_explicit:
        raise RefusalError("Specify target_object explicitly in photo_peel_ops", code="VALIDATION")
    obj = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)
    if obj is None:
        raise RefusalError("Select or specify a target mesh object", code="VALIDATION")
    if scene is not None and obj.name not in scene.objects:
        raise RefusalError(f"Active object '{obj.name}' does not belong to the active scene", code="STALE_DEPENDENCY")
    return obj


def _narrow_workspace_read_path(raw_fp, workspace_root):
    ws = str(workspace_root or "").strip()
    if ws:
        from ...v330_domain_nodes_scene_spec import validate_workspace_path
        try:
            raw_fp = validate_workspace_path(raw_fp, ws)
        except ValueError as err:
            raise RefusalError(str(err), code="READ_ONLY") from err
    return str(require_read_path(raw_fp, forbid_symlinks=True))


def _create_swatch_material(scene, swatch_name, res, src_meta, params):
    """Create or refresh a scene-scoped PBR material with ``use_fake_user = True`` so save/reload never purges it."""
    cfg = res["resolved_params"]
    stem = safe_filename(swatch_name, fallback="Swatch", max_len=32)
    scene_tag = scene.name if scene is not None else "Scene"
    base_mat_name = f"Peel_{stem}_PBR"
    existing = bpy.data.materials.get(base_mat_name)
    if (existing is not None and existing.library is None and getattr(existing, "override_library", None) is None
            and existing.get("angelo_peel_scene", scene_tag) == scene_tag):
        mat = existing
        real_users = existing.users - int(existing.use_fake_user)
        reuse = existing if real_users <= 1 else None
    else:
        mat_name = base_mat_name if existing is None else f"Peel_{safe_filename(scene_tag, max_len=12)}_{stem}_PBR"
        mat = bpy.data.materials.new(name=mat_name)
        reuse = None
    mat.use_fake_user = True
    mat["angelo_peel_scene"] = scene_tag
    mat["angelo_peel_swatch_name"] = swatch_name
    if mat.node_tree is None:
        mat.use_nodes = True

    old_imgs, old_pom_grps = ibl.collect_owned_resources(reuse)
    ibl.detach_owned_pom_groups(reuse)

    pack = bool(cfg["pack_images"])
    base_prefix = safe_filename(mat.name, fallback=stem, max_len=36)
    imgs = {
        "BASE_COLOR": ibl.write_blender_image(
            f"{base_prefix}_BaseColor", res["base_color"], non_color=False, float_buffer=False,
            pack=pack, owned_img=ibl.find_owned_image(reuse, "BASE_COLOR"),
        ),
        "ROUGHNESS": ibl.write_blender_image(
            f"{base_prefix}_Roughness", res["roughness"], non_color=True, float_buffer=False,
            pack=pack, owned_img=ibl.find_owned_image(reuse, "ROUGHNESS"),
        ),
        "NORMAL": ibl.write_blender_image(
            f"{base_prefix}_Normal", res["normal"], non_color=True, float_buffer=True,
            pack=pack, owned_img=ibl.find_owned_image(reuse, "NORMAL"),
        ),
        "HEIGHT": ibl.write_blender_image(
            f"{base_prefix}_Height", res["height"], non_color=True, float_buffer=True,
            pack=pack, owned_img=ibl.find_owned_image(reuse, "HEIGHT"),
        ),
        "AO": ibl.write_blender_image(
            f"{base_prefix}_AO", res["ao"], non_color=True, float_buffer=False,
            pack=pack, owned_img=ibl.find_owned_image(reuse, "AO"),
        ),
        "METALLIC": (
            ibl.write_blender_image(
                f"{base_prefix}_Metallic", res["metallic"], non_color=True, float_buffer=False,
                pack=pack, owned_img=ibl.find_owned_image(reuse, "METALLIC"),
            )
            if res["metallic"] is not None else None
        ),
        "SOURCE": bpy.data.images.get(src_meta.get("source_image") or ""),
        "_has_alpha": bool(float(np.min(res["base_color"][..., 3])) < 0.995),
    }

    pom_grp = ibl.build_pbr_shader_tree(mat, imgs, cfg, uv_map=PEEL_UV_NAME, stage=None)
    keep_imgs = [imgs[k] for k in ("BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO", "METALLIC", "SOURCE") if imgs.get(k) is not None]
    ibl.cleanup_orphaned_resources(old_imgs, old_pom_grps, keep_imgs, keep_pom_grp=pom_grp, stage=None)

    map_names = {
        k: imgs[k].name for k in ("BASE_COLOR", "ROUGHNESS", "NORMAL", "HEIGHT", "AO", "METALLIC")
        if imgs.get(k) is not None
    }
    stored_params = {k: v for k, v in (params or {}).items() if k not in ("operation", "workspace_root", "filepath", "image_name")}
    _save_recipe(mat, {
        "version": 1,
        "source_image": src_meta.get("source_image", ""),
        "source_filepath": src_meta.get("source_filepath", ""),
        "params": stored_params,
        "resolved": cfg,
        "diagnostics": res["diagnostics"],
        "maps": map_names,
    })
    return mat, map_names


def _find_cached_source_image(filepath):
    if not filepath:
        return None
    for img in bpy.data.images:
        if img.get("angelo_peel_src_path") == filepath:
            return img
    return None


def _op_paint_surface(context, params, *, precomputed_seg=None, precomputed_verts_faces=None):
    return ops_paint.op_paint_surface(
        context, params,
        load_palette_fn=load_palette,
        resolve_target_fn=_resolve_target_object,
        require_editable_mesh_fn=_require_editable_mesh,
        precomputed_seg=precomputed_seg,
        precomputed_verts_faces=precomputed_verts_faces,
    )


def _op_extract_swatch(context, params):
    scene = getattr(context, "scene", None) or bpy.context.scene
    p = dict(params or {})

    want_paint = bool(p.get("target_object") and (
        p.get("surface_id") is not None or p.get("face_index") is not None or p.get("face_indices")
    ))
    if want_paint:
        paint_obj = _resolve_target_object(context, p.get("target_object"))
        _require_editable_mesh(paint_obj)

    raw_fp = str(p.get("filepath") or "").strip()
    if raw_fp:
        resolved_fp = _narrow_workspace_read_path(raw_fp, p.get("workspace_root"))
        cached_src = _find_cached_source_image(resolved_fp)
        if cached_src is not None and not p.get("image_name"):
            p["image_name"] = cached_src.name
            p.pop("filepath", None)
        else:
            p["filepath"] = resolved_fp
    p.pop("workspace_root", None)

    smode = normalize_seamless_mode(p)
    p["seamless_mode"] = smode
    p["make_seamless"] = smode != "OFF"
    if "seamless_overlap" in p and "seamless_blend" not in p:
        p["seamless_blend"] = float(p["seamless_overlap"])
    if not p.get("normal_format"):
        p["normal_format"] = "OPENGL"

    rgba_src, is_linear, stem, src_meta = ibl.resolve_source_image(p, existing_mat=None, allow_reuse=False)
    if raw_fp and src_meta.get("source_image"):
        s_img = bpy.data.images.get(src_meta["source_image"])
        if s_img is not None:
            s_img["angelo_peel_src_path"] = p.get("filepath") or src_meta.get("source_filepath", "")

    res = pmath.generate_pbr_maps(rgba_src, p, is_linear=is_linear, bottom_up=True)
    diag = res["diagnostics"]

    palette = load_palette(scene)
    raw_name = str(p.get("swatch_name") or "").strip()
    if not raw_name:
        base = safe_filename(stem, fallback="swatch", max_len=24)
        cand, idx = base, 2
        while cand in palette["swatches"]:
            cand, idx = f"{base}_{idx}", idx + 1
        swatch_name = cand
    else:
        swatch_name = raw_name[:64]

    mat, map_names = _create_swatch_material(scene, swatch_name, res, src_meta, p)
    w, h = int(diag["width"]), int(diag["height"])
    entry = {
        "name": swatch_name,
        "material": mat.name,
        "source_filepath": src_meta.get("source_filepath", ""),
        "source_image": src_meta.get("source_image", ""),
        "quad_corners": p.get("quad_corners"),
        "edge_bends": p.get("edge_bends"),
        "aspect_mode": str(p.get("aspect_mode") or "AUTO").upper(),
        "aspect": round(float(w) / float(max(h, 1)), 4),
        "width": w,
        "height": h,
        "surface_type": diag["detected_surface"],
        "seamless_mode": smode,
        "normal_format": res["resolved_params"]["normal_format"],
        "maps": map_names,
    }
    palette["swatches"][swatch_name] = entry
    palette["active_swatch"] = swatch_name
    save_palette(scene, palette)

    out = {
        "ok": True,
        "operation": "EXTRACT_SWATCH",
        "swatch": entry,
        "material": mat.name,
        "maps": map_names,
        "diagnostics": diag,
        "swatch_count": len(palette["swatches"]),
        "next_steps": [
            "Call SEGMENT_SURFACES on your mesh to inspect surface_id values, then PAINT_SURFACE to apply this swatch.",
            "Once painted with 1+ swatches, call PLAN_ATLAS or BUILD_ATLAS(output_dir=..., bake_to_mesh=True).",
        ],
    }
    if want_paint:
        paint_p = dict(p)
        paint_p["swatch_name"] = swatch_name
        out["paint"] = _op_paint_surface(context, paint_p)
    return out


def _op_list_swatches(context, _params):
    scene = getattr(context, "scene", None) or bpy.context.scene
    palette = load_palette(scene)
    swatches = list(palette["swatches"].values())
    return {
        "ok": True,
        "operation": "LIST_SWATCHES",
        "active_swatch": palette.get("active_swatch", ""),
        "swatches": swatches,
        "count": len(swatches),
        "ai_enhance": ai_enhance.inspect_image_gen_status(),
    }


def _op_delete_swatch(context, params):
    scene = getattr(context, "scene", None) or bpy.context.scene
    name = str(params.get("swatch_name") or "").strip()
    if not name:
        raise RefusalError("DELETE_SWATCH requires swatch_name", code="VALIDATION")
    palette = load_palette(scene)
    if name not in palette["swatches"]:
        raise RefusalError(f"Swatch '{name}' not found in Photo Peel palette", code="STALE_DEPENDENCY")
    removed = palette["swatches"].pop(name)
    if palette.get("active_swatch") == name:
        palette["active_swatch"] = next(iter(palette["swatches"]), "")
    save_palette(scene, palette)

    mat_name = removed.get("material")
    mat = bpy.data.materials.get(mat_name) if mat_name else None
    if mat is not None:
        mat.use_fake_user = False
        if mat.users == 0:
            old_imgs, old_pom = ibl.collect_owned_resources(mat)
            ibl.detach_owned_pom_groups(mat)
            bpy.data.materials.remove(mat)
            ibl.cleanup_orphaned_resources(old_imgs, old_pom, [])
    return {
        "ok": True,
        "operation": "DELETE_SWATCH",
        "deleted": name,
        "active_swatch": palette["active_swatch"],
        "remaining": len(palette["swatches"]),
    }


def apply_photo_peel_ops(context, operation):
    """Unified Blender dispatch entry point for ``photo_peel_ops``."""
    params = dict(operation.get("parameters") or {})
    op = str(params.get("operation") or "LIST_SWATCHES").upper()
    if op == "EXTRACT_SWATCH":
        return _op_extract_swatch(context, params)
    if op == "LIST_SWATCHES":
        return _op_list_swatches(context, params)
    if op == "DELETE_SWATCH":
        return _op_delete_swatch(context, params)
    if op == "SEGMENT_SURFACES":
        return ops_paint.op_segment_surfaces(context, params, resolve_target_fn=_resolve_target_object)
    if op == "PAINT_SURFACE":
        return _op_paint_surface(context, params)
    if op == "PLAN_ATLAS":
        return ops_atlas.op_plan_atlas(context, params, load_palette_fn=load_palette)
    if op == "BUILD_ATLAS":
        return ops_atlas.op_build_atlas(
            context, params,
            load_palette_fn=load_palette,
            resolve_target_fn=_resolve_target_object,
            require_editable_mesh_fn=_require_editable_mesh,
            read_face_swatches_fn=read_face_swatches,
        )
    if op == "AI_ENHANCE_STATUS":
        return {"ok": True, "operation": "AI_ENHANCE_STATUS", **ai_enhance.inspect_image_gen_status()}
    if op == "AI_CLEAN_SWATCH":
        return ops_ai_clean.run_ai_clean_swatch(
            context, params,
            load_palette_fn=load_palette,
            read_swatch_maps_fn=ops_atlas.read_swatch_maps,
        )
    raise RefusalError(f"Unsupported photo_peel_ops operation: {op!r}", code="UNSUPPORTED")
