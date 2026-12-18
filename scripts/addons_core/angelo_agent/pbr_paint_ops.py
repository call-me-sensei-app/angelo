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


def compile_pbr_stack(obj, context=None):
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

    comp_color = np.full((res, res, 3), (0.55, 0.55, 0.58), dtype=np.float32)
    comp_rough = np.full((res, res, 3), 0.50, dtype=np.float32)
    comp_metal = np.full((res, res, 3), 0.00, dtype=np.float32)
    comp_height = np.full((res, res, 3), 0.50, dtype=np.float32)

    gy, gx = np.meshgrid(np.linspace(0, 1, res, dtype=np.float32), np.linspace(0, 1, res, dtype=np.float32), indexing="ij")
    proc_wave = 0.5 + 0.5 * np.sin(gx * 24.0 + np.cos(gy * 18.0))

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

        src_r = np.full((res, res, 3), float(lay.get("roughness", 0.5)), dtype=np.float32)
        src_m = np.full((res, res, 3), float(lay.get("metallic", 0.0)), dtype=np.float32)
        h_val = 0.5 + 0.5 * float(lay.get("height_offset", 0.0))
        src_h = np.full((res, res, 3), h_val, dtype=np.float32)

        if ltype == "PAINT" and lay.get("paint_image"):
            paint = load_image_hw4(lay["paint_image"], res, res)
            mask = mask * paint[..., 3]
            src_c = paint[..., :3]
            if lay.get("paint_rmh_image"):
                rmh = load_image_hw4(lay["paint_rmh_image"], res, res)
                src_r = np.repeat(rmh[..., 0:1], 3, axis=-1)
                src_m = np.repeat(rmh[..., 1:2], 3, axis=-1)
                src_h = np.repeat(rmh[..., 2:3], 3, axis=-1)
        elif ltype == "PROCEDURAL":
            bc = np.array(lay.get("base_color", [0.4, 0.4, 0.4])[:3], dtype=np.float32)
            src_c = bc * (0.65 + 0.35 * proc_wave[..., None])
        elif ltype == "ADJUSTMENT":
            bc = np.array(lay.get("base_color", [1.0, 1.0, 1.0])[:3], dtype=np.float32)
            src_c = np.clip(comp_color * bc, 0.0, 1.0)
        else:
            src_c = np.broadcast_to(np.array(lay.get("base_color", [0.55, 0.55, 0.58])[:3], dtype=np.float32), (res, res, 3)).copy()

        comp_color = _blend(comp_color, src_c, mask, bmode, opac)
        comp_rough = _blend(comp_rough, src_r, mask, bmode, opac)
        comp_metal = _blend(comp_metal, src_m, mask, bmode, opac)
        comp_height = _blend(comp_height, src_h, mask, bmode, opac)

    # Convert Height -> tangent-space Normal map via finite differences
    hp = np.pad(comp_height[..., 0], 1, mode="edge")
    dhx = (hp[1:-1, 2:] - hp[1:-1, :-2]) * 2.5
    dhy = (hp[2:, 1:-1] - hp[:-2, 1:-1]) * 2.5
    nx, ny, nz = -dhx, -dhy, np.ones_like(dhx)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz)
    nrm_rgb = np.stack([0.5 * (nx / nlen) + 0.5, 0.5 * (ny / nlen) + 0.5, 0.5 * (nz / nlen) + 0.5], axis=-1)

    base = obj.name[:24]
    def _rgba(rgb):
        out = np.ones((res, res, 4), dtype=np.float32)
        out[..., :3] = rgb
        return out

    ch_imgs = {
        "BASE_COLOR": save_image_data(f"{base}_PBR_BaseColor", _rgba(comp_color), non_color=False, context=context),
        "ROUGHNESS": save_image_data(f"{base}_PBR_Roughness", _rgba(comp_rough), non_color=True, context=context),
        "METALLIC": save_image_data(f"{base}_PBR_Metallic", _rgba(comp_metal), non_color=True, context=context),
        "HEIGHT": save_image_data(f"{base}_PBR_Height", _rgba(comp_height), non_color=True, context=context),
        "NORMAL": save_image_data(f"{base}_PBR_Normal", _rgba(nrm_rgb), non_color=True, context=context),
    }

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
