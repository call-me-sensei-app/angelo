# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive 3D PBR paint layer stack compositor, smart materials, brush library ops & normal compiler."""

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .pbr_bake_maps import (
    bake_support_maps,
    ensure_uv_map,
    load_image_hw4,
    load_pbr_stack,
    save_image_data,
    save_pbr_stack,
)
from .pbr_brush_tool import dab_multichannel_uvs, paint_painterly_stroke, project_world_points_to_uvs
from .pbr_paint_spec import PBR_STACK_PROP, SMART_MATERIAL_PRESETS
from .refusal_codes import RefusalError
from .studios.pbr_paint_v2 import brush_library, udim_shader


def _blend(dst, src, mask, mode, opacity):
    alpha = np.clip(mask * float(opacity), 0.0, 1.0)[..., None]
    if mode == "MULTIPLY":
        blended = dst * src
    elif mode == "ADD":
        blended = np.clip(dst + src, 0.0, 1.0)
    elif mode == "SCREEN":
        blended = 1.0 - (1.0 - dst) * (1.0 - src)
    elif mode == "OVERLAY":
        blended = np.where(dst < 0.5, 2.0 * dst * src, 1.0 - 2.0 * (1.0 - dst) * (1.0 - src))
    else:
        blended = src
    return np.clip(dst * (1.0 - alpha) + blended * alpha, 0.0, 1.0)


def _rgba(arr, res):
    out = np.ones((res, res, 4), dtype=np.float32)
    if arr.ndim == 2:
        out[..., 0] = out[..., 1] = out[..., 2] = arr
    else:
        out[..., :3] = arr
    return out


def compile_pbr_stack(obj, context=None, *, pack=True, rebuild_nodes=True, dirty_tiles=None):
    """Composite visible non-destructive PBR layers via 128x128 C++/GPU dirty-tile engine & wire shader."""
    from .studios.pbr_paint_v2.engine import _GLOBAL_DIRTY_TRACKER, composite_dirty_tiles_v2

    ensure_uv_map(obj)
    stack = load_pbr_stack(obj)
    res = int(stack.get("resolution") or 256)
    is_preview = context is not None and hasattr(context, "track_id")
    smaps = stack.get("support_maps") or {}
    if not smaps or any(bpy.data.images.get(n) is None for n in smaps.values()):
        smaps = bake_support_maps(obj, res, context=context)
        stack = load_pbr_stack(obj)

    # .copy() single-channel slices immediately so 4K/8K 4-channel intermediates are freed!
    curv = load_image_hw4(smaps["CURVATURE"], res, res)[..., 0].copy()
    ao = load_image_hw4(smaps["AO"], res, res)[..., 0].copy()
    thick = load_image_hw4(smaps["THICKNESS"], res, res)[..., 0].copy()
    world_up = load_image_hw4(smaps["WORLD_UP"], res, res)[..., 0].copy() if "WORLD_UP" in smaps else np.full((res, res), 0.5, dtype=np.float32)
    mat_id_rgb = load_image_hw4(smaps["MATERIAL_ID"], res, res)[..., :3].copy() if "MATERIAL_ID" in smaps else None

    prev_prefix = f"preview:{id(context)}:" if is_preview else ""
    cache_key = f"{prev_prefix}{getattr(obj, 'session_uid', id(obj))}:{obj.name}:1001"
    bufs, was_new = _GLOBAL_DIRTY_TRACKER.get_or_alloc_buffers(cache_key, res)
    eff_tiles = None if (was_new or dirty_tiles is None) else list(dirty_tiles)

    def _paint_loader(img_name, target_res):
        return load_image_hw4(img_name, target_res, target_res)

    world_pos, world_nrm = None, None
    if any(lay.get("visible", True) and lay.get("triplanar") and str(lay.get("layer_type", "")).upper() == "PROCEDURAL"
           for lay in stack.get("layers", [])):
        from .pbr_bake_maps import bake_triplanar_world_maps
        world_pos, world_nrm = bake_triplanar_world_maps(obj, res)

    comp_color, comp_rough, comp_metal, comp_height, nrm_rgb, comp_stats = composite_dirty_tiles_v2(
        res, stack.get("layers", []), dirty_tiles=eff_tiles,
        curv=curv, ao=ao, thick=thick, world_up=world_up,
        world_pos=world_pos, world_nrm=world_nrm, mat_id_rgb=mat_id_rgb,
        paint_loader=_paint_loader, buffers=bufs, normal_strength=2.5,
    )

    base = obj.name[:24]
    ch_imgs = {
        "BASE_COLOR": save_image_data(f"{base}_PBR_BaseColor", _rgba(comp_color, res), non_color=False, context=context, pack=pack),
        "ROUGHNESS": save_image_data(f"{base}_PBR_Roughness", _rgba(comp_rough, res), non_color=True, context=context, pack=pack),
        "METALLIC": save_image_data(f"{base}_PBR_Metallic", _rgba(comp_metal, res), non_color=True, context=context, pack=pack),
        "HEIGHT": save_image_data(f"{base}_PBR_Height", _rgba(comp_height, res), non_color=True, context=context, pack=pack),
        "NORMAL": save_image_data(f"{base}_PBR_Normal", _rgba(nrm_rgb, res), non_color=True, context=context, pack=pack),
    }
    for img in ch_imgs.values():
        if hasattr(img, "update"):
            img.update()

    # Compile extra painted UDIM tiles (>1001) through full composite_dirty_tiles_v2 (including HEIGHT_BLEND & NORMAL).
    extra_tiles = sorted({
        t for lay in stack.get("layers", []) if lay.get("visible", True)
        for udict in (lay.get("udim_paint_images"), lay.get("udim_rmh_images"), lay.get("udim_mask_images"))
        if isinstance(udict, dict) for t in udict.keys()
    })
    extra_ch_imgs = {k: {} for k in ("BASE_COLOR", "ROUGHNESS", "METALLIC", "HEIGHT", "NORMAL")}
    for t_str in extra_tiles:
        tile_layers = []
        for lay in stack.get("layers", []):
            if not lay.get("visible", True):
                continue
            tl = dict(lay)
            tl["paint_image"] = (lay.get("udim_paint_images") or {}).get(t_str)
            tl["paint_rmh_image"] = (lay.get("udim_rmh_images") or {}).get(t_str)
            tl["mask_image"] = (lay.get("udim_mask_images") or {}).get(t_str)
            if str(tl.get("layer_type", "")).upper() == "PAINT" and not (tl["paint_image"] or tl["paint_rmh_image"]):
                continue
            tile_layers.append(tl)
        tc, tr, tm, th, tn, _tstats = composite_dirty_tiles_v2(
            res, tile_layers, dirty_tiles=None, curv=curv, ao=ao, thick=thick, world_up=world_up,
            mat_id_rgb=mat_id_rgb, paint_loader=_paint_loader, buffers=None, normal_strength=2.5,
        )
        for ckey, arr, nc in (("BASE_COLOR", tc, False), ("ROUGHNESS", tr, True), ("METALLIC", tm, True), ("HEIGHT", th, True), ("NORMAL", tn, True)):
            nm = f"{base}_PBR_{'BaseColor' if ckey == 'BASE_COLOR' else ckey.title()}.{t_str}"
            img = save_image_data(nm, _rgba(arr, res), non_color=nc, context=context, pack=pack)
            if hasattr(img, "update"):
                img.update()
            extra_ch_imgs[ckey][t_str] = img

    mat_name = f"Angelo_PBR_Layered_{base}"
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    mat = bpy.data.materials.get(mat_name)
    if is_preview:
        if mat is None or mat not in owned:
            mat = bpy.data.materials.new(mat_name)
            context.track_id(mat)
    elif mat is None:
        mat = bpy.data.materials.new(mat_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    if context is not None and hasattr(context, "owned_ids"):
        context.owned_ids.add(mat.node_tree)
    nt = mat.node_tree
    existing_imgs = {getattr(n, "image", None) for n in nt.nodes if getattr(n, "type", "") == "TEX_IMAGE"}
    needed_imgs = set(ch_imgs.values()) | {im for d in extra_ch_imgs.values() for im in d.values()}
    can_reuse_nodes = (not rebuild_nodes) and needed_imgs.issubset(existing_imgs)
    if not can_reuse_nodes:
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

        def _add_tex(img, label, loc_y):
            n = nt.nodes.new("ShaderNodeTexImage")
            n.image = img
            n.label = label
            n.location = (-480, loc_y)
            return n

        t_col = _add_tex(ch_imgs["BASE_COLOR"], "Base Color", 260)
        t_rgh = _add_tex(ch_imgs["ROUGHNESS"], "Roughness", 40)
        t_met = _add_tex(ch_imgs["METALLIC"], "Metallic", -160)
        t_nrm = _add_tex(ch_imgs["NORMAL"], "Normal", -380)
        _add_tex(ch_imgs["HEIGHT"], "Height", -580)
        for idx, (skey, sname) in enumerate(sorted(smaps.items())):
            simg = bpy.data.images.get(sname)
            if simg is not None:
                sn = _add_tex(simg, f"Support {skey}", 260 - idx * 210)
                sn.location = (-820, 260 - idx * 210)
        for idx, lay in enumerate(stack.get("layers", [])):
            for k_img, pref in (("paint_image", "Paint"), ("paint_rmh_image", "RMH"), ("mask_image", "Mask")):
                if lay.get(k_img):
                    pimg = bpy.data.images.get(lay[k_img])
                    if pimg is not None:
                        pn = _add_tex(pimg, f"{pref} {lay.get('name', idx)}", -600 - idx * 210)
                        pn.location = (-820, -600 - idx * 210)
        s_col = udim_shader.wire_extra_udim_channel(nt, t_col.outputs["Color"], extra_ch_imgs["BASE_COLOR"], 260)
        s_rgh = udim_shader.wire_extra_udim_channel(nt, t_rgh.outputs["Color"], extra_ch_imgs["ROUGHNESS"], 40)
        s_met = udim_shader.wire_extra_udim_channel(nt, t_met.outputs["Color"], extra_ch_imgs["METALLIC"], -160)
        s_nrm = udim_shader.wire_extra_udim_channel(nt, t_nrm.outputs["Color"], extra_ch_imgs["NORMAL"], -380)
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.location = (-160, -380)
        nt.links.new(s_col, bsdf.inputs["Base Color"])
        nt.links.new(s_rgh, bsdf.inputs["Roughness"])
        nt.links.new(s_met, bsdf.inputs["Metallic"])
        nt.links.new(s_nrm, nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    if not obj.data.materials:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat
    return {
        "material": mat.name, "resolution": res, "layer_count": len(stack.get("layers", [])),
        "channels": {k: v.name for k, v in ch_imgs.items()}, "extra_udims": extra_tiles,
        "support_maps": smaps, "backend": comp_stats["backend"],
        "dirty_tiles": comp_stats["dirty_tiles"], "total_tiles": comp_stats["total_tiles"],
        "composite_ms": comp_stats["elapsed_ms"],
    }


def apply_pbr_paint_layer(context, obj, operation):
    """Execute ``pbr_paint_layer`` on staged or direct Blender object."""
    params = operation["parameters"]
    op = params["operation"]
    scene_obj = getattr(bpy.context, "scene", None) or getattr(context, "scene", None)
    is_preview = context is not None and hasattr(context, "track_id")
    if op in {"LIST_BRUSHES", "IMPORT_BRUSHES", "SAVE_BRUSH_PRESET", "DELETE_BRUSH_PRESET"}:
        if obj is not None:
            _mesh(context, obj)
        return udim_shader.apply_brush_library_op(context, obj, operation, params, scene_obj, is_preview)

    _mesh(context, obj)
    stack = load_pbr_stack(obj)
    res = int(params["resolution"]) if params.get("resolution") is not None else int(stack.get("resolution") or 256)
    if params.get("resolution") is not None or "resolution" not in stack:
        stack["resolution"] = res

    summary = None
    if op == "BAKE_SUPPORT_MAPS":
        bake_support_maps(obj, res, context=context)
    elif op == "INIT_STACK":
        if not stack["layers"]:
            stack["layers"].append({
                "name": params.get("layer_name") or "Base_Fill", "layer_type": "FILL", "blend_mode": "MIX",
                "opacity": 1.0, "visible": True, "mask_source": "NONE", "mask_threshold": 0.5, "mask_invert": False,
                "base_color": list(params["base_color"]), "roughness": float(params["roughness"]),
                "metallic": float(params["metallic"]), "height_offset": float(params["height_offset"]),
            })
        save_pbr_stack(obj, stack)
    elif op == "ADD_LAYER":
        lname = params.get("layer_name") or f"Layer_{len(stack['layers']) + 1:02d}"
        opac = 1.0 if params.get("opacity") is None else float(params["opacity"])
        entry = {
            "name": lname, "layer_type": params["layer_type"], "blend_mode": params["blend_mode"],
            "opacity": opac, "visible": bool(params["visible"]), "mask_source": params["mask_source"],
            "mask_threshold": float(params["mask_threshold"]), "mask_contrast": float(params.get("mask_contrast", 1.5)),
            "mask_invert": bool(params["mask_invert"]), "height_blend_contrast": float(params.get("height_blend_contrast", 0.15)),
            "triplanar": bool(params.get("triplanar", False)), "procedural_pattern": str(params.get("procedural_pattern") or "PERLIN_FBM"),
            "procedural_scale": float(params.get("procedural_scale", 6.0)),
            "material_id_color": list(params.get("material_id_color") or [0.88, 0.28, 0.24, 1.0]),
            "base_color": list(params["base_color"]), "roughness": float(params["roughness"]),
            "metallic": float(params["metallic"]), "height_offset": float(params["height_offset"]),
        }
        if params["layer_type"] == "PAINT":
            img_name = f"{obj.name[:16]}_Paint_{lname[:16]}"
            saved = save_image_data(img_name, np.zeros((res, res, 4), dtype=np.float32), non_color=False, context=context)
            entry["paint_image"] = saved.name
        stack["layers"].append(entry)
        save_pbr_stack(obj, stack)
    elif op == "UPDATE_LAYER":
        for lay in stack["layers"]:
            if lay["name"] == params["layer_name"]:
                lay.update({
                    "blend_mode": params["blend_mode"],
                    "opacity": float(lay.get("opacity", 1.0) if params.get("opacity") is None else params["opacity"]),
                    "visible": bool(params["visible"]), "mask_source": params["mask_source"],
                    "mask_threshold": float(params["mask_threshold"]),
                    "mask_contrast": float(params.get("mask_contrast", lay.get("mask_contrast", 1.5))),
                    "mask_invert": bool(params["mask_invert"]),
                    "height_blend_contrast": float(params.get("height_blend_contrast", lay.get("height_blend_contrast", 0.15))),
                    "triplanar": bool(params.get("triplanar", lay.get("triplanar", False))),
                    "procedural_pattern": str(params.get("procedural_pattern") or lay.get("procedural_pattern") or "PERLIN_FBM"),
                    "procedural_scale": float(params.get("procedural_scale", lay.get("procedural_scale", 6.0))),
                    "material_id_color": list(params.get("material_id_color") or [0.88, 0.28, 0.24, 1.0]),
                    "base_color": list(params["base_color"]), "roughness": float(params["roughness"]),
                    "metallic": float(params["metallic"]), "height_offset": float(params["height_offset"]),
                })
        save_pbr_stack(obj, stack)
    elif op == "REMOVE_LAYER":
        stack["layers"] = [l for l in stack["layers"] if l["name"] != params["layer_name"]]
        save_pbr_stack(obj, stack)
    elif op == "REORDER_LAYER":
        idx = next((i for i, l in enumerate(stack["layers"]) if l["name"] == params["layer_name"]), None)
        if idx is not None:
            item = stack["layers"].pop(idx)
            stack["layers"].insert(max(0, min(len(stack["layers"]), int(params["to_index"]))), item)
            save_pbr_stack(obj, stack)
    elif op in {"PAINT_STROKE", "PAINT_3D_STROKE", "PAINT_MASK_STROKE", "ERASE_STROKE"}:
        lname = params.get("layer_name") or "Paint_01"
        lay = next((l for l in stack["layers"] if l["name"] == lname), None)
        if lay is None:
            lay = {"name": lname, "layer_type": "PAINT", "blend_mode": params["blend_mode"], "opacity": 1.0,
                   "visible": True, "mask_source": "NONE", "base_color": list(params["base_color"]),
                   "roughness": float(params["roughness"]), "metallic": float(params["metallic"]),
                   "height_offset": float(params["height_offset"])}
            stack["layers"].append(lay)
        pts_3d = params.get("stroke_points_3d") or []
        uv_pts = params.get("uv_points") or []
        ptarget = "MASK" if op == "PAINT_MASK_STROKE" else ("ERASE" if op == "ERASE_STROKE" else "CHANNELS")
        dirty_tiles = set()
        try:
            stroke_info = paint_painterly_stroke(
                obj, lay, res,
                points_3d=pts_3d if pts_3d else None,
                uv_point=None if (pts_3d or uv_pts) else params.get("uv_point"),
                uv_points=uv_pts if (not pts_3d and uv_pts) else None,
                base_color=params["base_color"], roughness=float(params["roughness"]),
                metallic=float(params["metallic"]), height_offset=float(params["height_offset"]),
                brush_radius=float(params["brush_radius"]),
                brush_hardness=params.get("brush_hardness"),
                brush_flow=params.get("brush_flow"),
                opacity=params.get("opacity"),
                paint_target=ptarget, channels=str(params.get("channels") or "ALL"),
                mask_value=params.get("mask_value"),
                stencil=str(params.get("stencil") or "ROUND_SOFT"),
                brush_preset=params.get("brush_preset"), brush_override=params.get("brush"),
                seed=params.get("seed"), radius_space=str(params.get("radius_space") or "UV"),
                mirror_x=bool(params.get("mirror_x", False)),
                pressures=params.get("stroke_pressures") or None, tilts=params.get("stroke_tilts") or None,
                pressure_gamma=float(params.get("pressure_gamma", 1.0)), tilt_gamma=float(params.get("tilt_gamma", 1.0)),
                tilt_aspect_strength=float(params.get("tilt_aspect_strength", 0.65)),
                context=context, scene=scene_obj, dirty_tiles_out=dirty_tiles,
                strict=True, preview_mode=is_preview,
            )
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        save_pbr_stack(obj, stack)
        summary = compile_pbr_stack(obj, context=context, dirty_tiles=(sorted(dirty_tiles) if dirty_tiles else None))
        for k in ("brush_digest", "seed", "dabs", "brush_backend", "resolve_backend", "resolved_preset",
                  "tip_id", "effective_hardness", "effective_flow", "effective_opacity", "channels",
                  "warnings", "lost_features", "buildup_note"):
            if k in stroke_info:
                summary[k] = stroke_info[k]
    elif op == "APPLY_SMART_MATERIAL":
        preset = SMART_MATERIAL_PRESETS[params["smart_preset"]]
        bake_support_maps(obj, res, context=context)
        stack = load_pbr_stack(obj)
        stack["resolution"] = res
        stack["layers"].append({
            "name": f"Smart_{params['smart_preset']}_Base",
            "layer_type": "PROCEDURAL" if preset.get("pattern") else "FILL",
            "procedural_pattern": preset.get("pattern", "PERLIN_FBM"), "procedural_scale": 6.0,
            "triplanar": bool(preset.get("triplanar", False)), "blend_mode": "MIX", "opacity": 1.0, "visible": True,
            "mask_source": "NONE", "base_color": preset["base_color"],
            "roughness": preset["roughness"], "metallic": preset["metallic"], "height_offset": 0.0,
        })
        stack["layers"].append({
            "name": f"Smart_{params['smart_preset']}_Wear",
            "layer_type": "FILL", "blend_mode": "HEIGHT_BLEND", "opacity": preset["wear_strength"], "visible": True,
            "mask_source": "EDGE_WEAR", "mask_threshold": 0.54, "mask_contrast": 2.0, "mask_invert": False,
            "height_blend_contrast": float(preset.get("height_blend_contrast", 0.15)),
            "base_color": preset["edge_color"], "roughness": preset["edge_roughness"],
            "metallic": float(preset.get("edge_metallic", preset["metallic"])), "height_offset": 0.18,
        })
        if float(preset.get("dirt_strength", 0.0)) > 0.01:
            stack["layers"].append({
                "name": f"Smart_{params['smart_preset']}_Grunge",
                "layer_type": "FILL", "blend_mode": "HEIGHT_BLEND", "opacity": float(preset["dirt_strength"]), "visible": True,
                "mask_source": "GRUNGE", "mask_threshold": 0.65, "mask_contrast": 1.8, "mask_invert": False,
                "height_blend_contrast": float(preset.get("height_blend_contrast", 0.15)),
                "base_color": preset.get("cavity_color", [0.14, 0.12, 0.10, 1.0]),
                "roughness": float(preset.get("cavity_roughness", 0.86)), "metallic": 0.0, "height_offset": -0.15,
            })
        if float(preset.get("dust_strength", 0.0)) > 0.01:
            stack["layers"].append({
                "name": f"Smart_{params['smart_preset']}_Dust",
                "layer_type": "FILL", "blend_mode": "MIX", "opacity": float(preset["dust_strength"]), "visible": True,
                "mask_source": "DUST", "mask_threshold": 0.62, "mask_contrast": 2.2, "mask_invert": False,
                "base_color": [0.68, 0.66, 0.62, 1.0], "roughness": 0.92, "metallic": 0.0, "height_offset": 0.05,
            })
        save_pbr_stack(obj, stack)

    if summary is None:
        summary = compile_pbr_stack(obj, context=context)
    summary["brush_library"] = brush_library.list_brush_library(scene_obj, offset=0, limit=50)
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_pbr_paint_targets", []).append(operation["target"])
    _update_stage(context)
    return _readback(obj, operation, pbr_stack=summary)


def commit_pbr_paint_stacks(stage, live_scene=None, undo_journal=None):
    udim_shader.commit_brush_library_ops(stage, live_scene or getattr(bpy.context, "scene", None), undo_journal=undo_journal)
    originals, aliases = getattr(stage, "originals", {}), getattr(stage.context, "aliases", {})
    for handle in stage.extras.get("v260_pbr_paint_targets") or ():
        live = originals.get(handle) or aliases.get(handle)
        if live is None or live.data is None:
            continue
        raw = live.data.get(PBR_STACK_PROP)
        if not raw:
            continue
        had, prev, oname = PBR_STACK_PROP in live, live.get(PBR_STACK_PROP), live.name
        if undo_journal is not None:
            def _rb(nm=oname, h=had, p=prev):
                o = bpy.data.objects.get(nm)
                if o is not None:
                    if h:
                        o[PBR_STACK_PROP] = p
                    else:
                        o.pop(PBR_STACK_PROP, None)
            undo_journal.append(_rb)
        live[PBR_STACK_PROP] = raw
