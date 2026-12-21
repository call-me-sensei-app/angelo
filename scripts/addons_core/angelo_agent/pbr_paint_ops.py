# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive 3D PBR paint layer stack compositor, smart materials, and normal compiler."""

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
from .pbr_brush_tool import dab_multichannel_uvs, project_world_points_to_uvs
from .pbr_paint_spec import (
    PBR_STACK_PROP,
    SMART_MATERIAL_PRESETS,
)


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


def compile_pbr_stack(obj, context=None, *, pack=True, rebuild_nodes=True):
    """Composite all visible non-destructive PBR layers into channels and wire shader node tree."""
    ensure_uv_map(obj)
    stack = load_pbr_stack(obj)
    res = int(stack.get("resolution") or 256)
    smaps = stack.get("support_maps") or {}
    if not smaps or any(bpy.data.images.get(n) is None for n in smaps.values()):
        smaps = bake_support_maps(obj, res, context=context)
        stack = load_pbr_stack(obj)

    curv = load_image_hw4(smaps["CURVATURE"], res, res)[..., 0]
    ao = load_image_hw4(smaps["AO"], res, res)[..., 0]
    thick = load_image_hw4(smaps["THICKNESS"], res, res)[..., 0]
    mat_id_rgb = load_image_hw4(smaps["MATERIAL_ID"], res, res)[..., :3] if "MATERIAL_ID" in smaps else None

    # v3.1.0 RAM optimization: keep scalar channels 1-channel (H, W) instead of 3-channel (H, W, 3)
    # -> 3x lower peak RAM & 3x faster compositing at 4K/8K; compute meshgrid lazily only if needed.
    comp_color = np.empty((res, res, 3), dtype=np.float32)
    comp_color[..., 0], comp_color[..., 1], comp_color[..., 2] = 0.55, 0.55, 0.58
    comp_rough = np.full((res, res), 0.50, dtype=np.float32)
    comp_metal = np.zeros((res, res), dtype=np.float32)
    comp_height = np.full((res, res), 0.50, dtype=np.float32)
    proc_wave = None

    def _blend_scalar(dst, src, msk, mode, opac):
        a = np.clip(msk * float(opac), 0.0, 1.0)
        if mode == "MULTIPLY":
            res_v = dst * src
        elif mode == "ADD":
            res_v = np.clip(dst + src, 0.0, 1.0)
        elif mode == "SCREEN":
            res_v = 1.0 - (1.0 - dst) * (1.0 - src)
        elif mode == "OVERLAY":
            res_v = np.where(dst < 0.5, 2.0 * dst * src, 1.0 - 2.0 * (1.0 - dst) * (1.0 - src))
        else:
            res_v = src
        return np.clip(dst * (1.0 - a) + res_v * a, 0.0, 1.0)

    for lay in stack.get("layers", []):
        if not lay.get("visible", True):
            continue
        msrc = str(lay.get("mask_source") or "NONE").upper()
        thresh = float(lay.get("mask_threshold", 0.52))
        if msrc == "CURVATURE_EDGES":
            mask = np.clip((curv - thresh) / max(0.05, 1.0 - thresh), 0.0, 1.0)
        elif msrc == "AO_CAVITY":
            mask = np.clip((thresh - ao) / max(0.05, thresh), 0.0, 1.0)
        elif msrc == "THICKNESS":
            mask = thick
        elif msrc == "MATERIAL_ID" and mat_id_rgb is not None:
            tgt_c = np.array(lay.get("material_id_color", [0.88, 0.28, 0.24, 1.0])[:3], dtype=np.float32)
            dist = np.linalg.norm(mat_id_rgb - tgt_c[None, None, :], axis=-1)
            tol = max(0.05, 1.0 - thresh)
            mask = np.clip(1.0 - dist / tol, 0.0, 1.0)
        else:
            mask = np.ones((res, res), dtype=np.float32)
        if lay.get("mask_image"):
            painted_mask = load_image_hw4(lay["mask_image"], res, res)[..., 0]
            mask = mask * painted_mask
        if lay.get("mask_invert"):
            mask = 1.0 - mask

        ltype = str(lay.get("layer_type") or "FILL").upper()
        opac = float(lay.get("opacity", 1.0))
        bmode = str(lay.get("blend_mode") or "MIX").upper()

        src_r = float(lay.get("roughness", 0.5))
        src_m = float(lay.get("metallic", 0.0))
        src_h = 0.5 + 0.5 * float(lay.get("height_offset", 0.0))

        if ltype == "PAINT" and lay.get("paint_image"):
            paint = load_image_hw4(lay["paint_image"], res, res)
            mask = mask * paint[..., 3]
            src_c = paint[..., :3]
            if lay.get("paint_rmh_image"):
                rmh = load_image_hw4(lay["paint_rmh_image"], res, res)
                src_r, src_m, src_h = rmh[..., 0], rmh[..., 1], rmh[..., 2]
        elif ltype == "PROCEDURAL":
            if proc_wave is None:
                lin = np.linspace(0, 1, res, dtype=np.float32)
                gy, gx = np.meshgrid(lin, lin, indexing="ij")
                proc_wave = 0.5 + 0.5 * np.sin(gx * 24.0 + np.cos(gy * 18.0))
            bc = np.array(lay.get("base_color", [0.4, 0.4, 0.4])[:3], dtype=np.float32)
            src_c = bc * (0.65 + 0.35 * proc_wave[..., None])
        elif ltype == "ADJUSTMENT":
            bc = np.array(lay.get("base_color", [1.0, 1.0, 1.0])[:3], dtype=np.float32)
            src_c = np.clip(comp_color * bc, 0.0, 1.0)
        else:
            src_c = np.array(lay.get("base_color", [0.55, 0.55, 0.58])[:3], dtype=np.float32)[None, None, :]

        comp_color = _blend(comp_color, src_c, mask, bmode, opac)
        comp_rough = _blend_scalar(comp_rough, src_r, mask, bmode, opac)
        comp_metal = _blend_scalar(comp_metal, src_m, mask, bmode, opac)
        comp_height = _blend_scalar(comp_height, src_h, mask, bmode, opac)

    # Convert Height -> tangent-space Normal map (GPU/C++ native when available, else NumPy)
    from .proc_texture_graph_engine import height_to_normal
    nrm_rgb = height_to_normal(comp_height, strength=2.5)

    base = obj.name[:24]
    def _rgba(arr):
        out = np.ones((res, res, 4), dtype=np.float32)
        if arr.ndim == 2:
            out[..., 0] = arr
            out[..., 1] = arr
            out[..., 2] = arr
        else:
            out[..., :3] = arr
        return out

    ch_imgs = {
        "BASE_COLOR": save_image_data(f"{base}_PBR_BaseColor", _rgba(comp_color), non_color=False, context=context, pack=pack),
        "ROUGHNESS": save_image_data(f"{base}_PBR_Roughness", _rgba(comp_rough), non_color=True, context=context, pack=pack),
        "METALLIC": save_image_data(f"{base}_PBR_Metallic", _rgba(comp_metal), non_color=True, context=context, pack=pack),
        "HEIGHT": save_image_data(f"{base}_PBR_Height", _rgba(comp_height), non_color=True, context=context, pack=pack),
        "NORMAL": save_image_data(f"{base}_PBR_Normal", _rgba(nrm_rgb), non_color=True, context=context, pack=pack),
    }
    for img in ch_imgs.values():
        if hasattr(img, "update"):
            img.update()

    # Compile any extra painted UDIM tiles (>1001) into matching channel images so strokes are never dropped.
    extra_tiles = sorted({
        t for lay in stack.get("layers", []) if lay.get("visible", True)
        for udict in (lay.get("udim_paint_images"), lay.get("udim_rmh_images"), lay.get("udim_mask_images"))
        if isinstance(udict, dict) for t in udict.keys()
    })
    for t_str in extra_tiles:
        tc, tr, tm, th = (
            np.full((res, res, 3), (0.55, 0.55, 0.58), dtype=np.float32),
            np.full((res, res), 0.50, dtype=np.float32),
            np.zeros((res, res), dtype=np.float32),
            np.full((res, res), 0.50, dtype=np.float32),
        )
        for lay in stack.get("layers", []):
            if not lay.get("visible", True):
                continue
            p_name = (lay.get("udim_paint_images") or {}).get(t_str)
            r_name = (lay.get("udim_rmh_images") or {}).get(t_str)
            m_name = (lay.get("udim_mask_images") or {}).get(t_str)
            if not (p_name or r_name or m_name):
                continue
            msk = load_image_hw4(m_name, res, res)[..., 0] if m_name else np.ones((res, res), dtype=np.float32)
            opac = float(lay.get("opacity", 1.0))
            bmode = str(lay.get("blend_mode") or "MIX").upper()
            if p_name:
                pa = load_image_hw4(p_name, res, res)
                msk = msk * pa[..., 3]
                tc = _blend(tc, pa[..., :3], msk, bmode, opac)
            if r_name:
                rm = load_image_hw4(r_name, res, res)
                tr = _blend_scalar(tr, rm[..., 0], msk, bmode, opac)
                tm = _blend_scalar(tm, rm[..., 1], msk, bmode, opac)
                th = _blend_scalar(th, rm[..., 2], msk, bmode, opac)
        save_image_data(f"{base}_PBR_BaseColor.{t_str}", _rgba(tc), non_color=False, context=context, pack=pack)
        save_image_data(f"{base}_PBR_Roughness.{t_str}", _rgba(tr), non_color=True, context=context, pack=pack)
        save_image_data(f"{base}_PBR_Metallic.{t_str}", _rgba(tm), non_color=True, context=context, pack=pack)
        save_image_data(f"{base}_PBR_Height.{t_str}", _rgba(th), non_color=True, context=context, pack=pack)

    mat_name = f"Angelo_PBR_Layered_{base}"
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    mat = bpy.data.materials.get(mat_name)
    if context is not None and hasattr(context, "track_id"):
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
    can_reuse_nodes = (not rebuild_nodes) and all(img in existing_imgs for img in ch_imgs.values())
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
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.location = (-200, -380)
        nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(t_rgh.outputs["Color"], bsdf.inputs["Roughness"])
        nt.links.new(t_met.outputs["Color"], bsdf.inputs["Metallic"])
        nt.links.new(t_nrm.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    if not obj.data.materials:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat
    return {
        "material": mat.name,
        "resolution": res,
        "layer_count": len(stack.get("layers", [])),
        "channels": {k: v.name for k, v in ch_imgs.items()},
        "support_maps": smaps,
    }


def apply_pbr_paint_layer(context, obj, operation):
    """Execute ``pbr_paint_layer`` on staged or direct Blender object."""
    _mesh(context, obj)
    params = operation["parameters"]
    op = params["operation"]
    stack = load_pbr_stack(obj)
    res = int(params.get("resolution") or stack.get("resolution") or 256)
    stack["resolution"] = res

    if op == "BAKE_SUPPORT_MAPS":
        bake_support_maps(obj, res, context=context)
    elif op == "INIT_STACK":
        if not stack["layers"]:
            stack["layers"].append({
                "name": params.get("layer_name") or "Base_Fill",
                "layer_type": "FILL",
                "blend_mode": "MIX",
                "opacity": 1.0,
                "visible": True,
                "mask_source": "NONE",
                "mask_threshold": 0.5,
                "mask_invert": False,
                "base_color": list(params["base_color"]),
                "roughness": float(params["roughness"]),
                "metallic": float(params["metallic"]),
                "height_offset": float(params["height_offset"]),
            })
            save_pbr_stack(obj, stack)
    elif op == "ADD_LAYER":
        lname = params.get("layer_name") or f"Layer_{len(stack['layers']) + 1:02d}"
        entry = {
            "name": lname,
            "layer_type": params["layer_type"],
            "blend_mode": params["blend_mode"],
            "opacity": float(params["opacity"]),
            "visible": bool(params["visible"]),
            "mask_source": params["mask_source"],
            "mask_threshold": float(params["mask_threshold"]),
            "mask_invert": bool(params["mask_invert"]),
            "material_id_color": list(params.get("material_id_color") or [0.88, 0.28, 0.24, 1.0]),
            "base_color": list(params["base_color"]),
            "roughness": float(params["roughness"]),
            "metallic": float(params["metallic"]),
            "height_offset": float(params["height_offset"]),
        }
        if params["layer_type"] == "PAINT":
            img_name = f"{obj.name[:16]}_Paint_{lname[:16]}"
            buf = np.zeros((res, res, 4), dtype=np.float32)
            saved = save_image_data(img_name, buf, non_color=False, context=context)
            entry["paint_image"] = saved.name
        stack["layers"].append(entry)
        save_pbr_stack(obj, stack)
    elif op == "UPDATE_LAYER":
        for lay in stack["layers"]:
            if lay["name"] == params["layer_name"]:
                lay.update({
                    "blend_mode": params["blend_mode"],
                    "opacity": float(params["opacity"]),
                    "visible": bool(params["visible"]),
                    "mask_source": params["mask_source"],
                    "mask_threshold": float(params["mask_threshold"]),
                    "mask_invert": bool(params["mask_invert"]),
                    "material_id_color": list(params.get("material_id_color") or [0.88, 0.28, 0.24, 1.0]),
                    "base_color": list(params["base_color"]),
                    "roughness": float(params["roughness"]),
                    "metallic": float(params["metallic"]),
                    "height_offset": float(params["height_offset"]),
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
    elif op in {"PAINT_STROKE", "PAINT_3D_STROKE", "PAINT_MASK_STROKE"}:
        lname = params.get("layer_name") or "Paint_01"
        lay = next((l for l in stack["layers"] if l["name"] == lname), None)
        if lay is None:
            lay = {"name": lname, "layer_type": "PAINT", "blend_mode": params["blend_mode"],
                   "opacity": float(params["opacity"]), "visible": True, "mask_source": "NONE",
                   "base_color": list(params["base_color"]), "roughness": float(params["roughness"]),
                   "metallic": float(params["metallic"]), "height_offset": float(params["height_offset"])}
            stack["layers"].append(lay)
        pts_3d = params.get("stroke_points_3d") or []
        if pts_3d:
            uvs = project_world_points_to_uvs(obj, pts_3d, mirror_x=bool(params.get("mirror_x", False)))
        else:
            uvs = [(float(params["uv_point"][0]), float(params["uv_point"][1]))]
        ptarget = "MASK" if op == "PAINT_MASK_STROKE" else "CHANNELS"
        dab_multichannel_uvs(
            obj, lay, res, uvs, params["base_color"],
            float(params["roughness"]), float(params["metallic"]), float(params["height_offset"]),
            float(params["brush_radius"]), float(params.get("brush_hardness", 0.55)),
            float(params.get("brush_flow", 0.85)), float(params["opacity"]),
            paint_target=ptarget, context=context,
        )
        save_pbr_stack(obj, stack)
    elif op == "APPLY_SMART_MATERIAL":
        preset = SMART_MATERIAL_PRESETS[params["smart_preset"]]
        bake_support_maps(obj, res, context=context)
        stack = load_pbr_stack(obj)
        stack["layers"].append({
            "name": f"Smart_{params['smart_preset']}_Base",
            "layer_type": "FILL", "blend_mode": "MIX", "opacity": 1.0, "visible": True,
            "mask_source": "NONE", "base_color": preset["base_color"],
            "roughness": preset["roughness"], "metallic": preset["metallic"], "height_offset": 0.0,
        })
        stack["layers"].append({
            "name": f"Smart_{params['smart_preset']}_Wear",
            "layer_type": "FILL", "blend_mode": "MIX", "opacity": preset["wear_strength"], "visible": True,
            "mask_source": "CURVATURE_EDGES", "mask_threshold": 0.54, "mask_invert": False,
            "base_color": preset["edge_color"], "roughness": preset["edge_roughness"],
            "metallic": preset["metallic"], "height_offset": -0.05,
        })
        save_pbr_stack(obj, stack)

    summary = compile_pbr_stack(obj, context=context)
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_pbr_paint_targets", []).append(operation["target"])
    _update_stage(context)
    return _readback(obj, operation, pbr_stack=summary)


def commit_pbr_paint_stacks(stage, undo_journal=None):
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
