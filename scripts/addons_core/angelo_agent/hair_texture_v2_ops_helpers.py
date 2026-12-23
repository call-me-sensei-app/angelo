# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Image packing, material acquisition, BVH raycaster, shader wiring, and batch-export helpers for ``hair_texture_v2_ops``."""

import json
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from . import (
    hair_strand_ops as sops,
    hair_texture_v2_math as tmath,
)
from .anime_char_shaders import srgb_to_linear_rgba
from .anime_npr_shader_group import (
    NPR_GROUP_NAME,
    NPR_GROUP_TAG,
    default_terminator_linear,
    instantiate_npr_group,
)
from .hair_strand_spec import POLICY_TEXTURE_V2


def _find_owned_slot_image(mat, slot_key):
    """Return an exclusively-owned v2 packed image attached to ``mat``'s tagged slot node, else None."""
    if mat is None or mat.node_tree is None or not slot_key:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.get("angelo_hair_v2_slot") == slot_key and node.image is not None:
            img = node.image
            if img.get("angelo_hair_tex_v2") and img.users <= 1:
                return img
    return None


def _write_packed_image(name, arr_hwc, *, colorspace="sRGB", stage=None, owned_img=None):
    """Write float32 ``(H, W, 3|4)`` or ``(H, W)`` array into a packed Blender Image.

    Never overwrites or removes an unrelated global image by name: only reuses ``owned_img``
    when explicitly proven exclusive to this material's v2 slot and matching dimensions.
    """
    h, w = int(arr_hwc.shape[0]), int(arr_hwc.shape[1])
    if arr_hwc.ndim == 2:
        rgba = np.empty((h, w, 4), dtype=np.float32)
        rgba[..., 0] = arr_hwc
        rgba[..., 1] = arr_hwc
        rgba[..., 2] = arr_hwc
        rgba[..., 3] = 1.0
    elif arr_hwc.shape[2] == 3:
        rgba = np.empty((h, w, 4), dtype=np.float32)
        rgba[..., :3] = arr_hwc
        rgba[..., 3] = 1.0
    else:
        rgba = np.asarray(arr_hwc, dtype=np.float32)

    img = None
    if stage is None and owned_img is not None and owned_img.users <= 1 and tuple(owned_img.size) == (w, h):
        img = owned_img
    if img is None:
        img = bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=False)
        if stage is not None:
            stage.track_id(img)
    try:
        img.colorspace_settings.name = colorspace
    except (TypeError, ValueError):
        pass
    img.pixels.foreach_set(np.clip(rgba, 0.0, 1.0).ravel())
    img.pack()
    img["angelo_hair_tex_v2"] = True
    return img


def _read_scalar_image(name, *, mat=None, slot_key=None):
    img = None
    if mat is not None and mat.node_tree is not None and slot_key:
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.get("angelo_hair_v2_slot") == slot_key and node.image is not None:
                img = node.image
                break
    if img is None and name:
        img = bpy.data.images.get(name)
    if img is None or img.size[0] <= 0 or img.size[1] <= 0:
        return None
    w, h = int(img.size[0]), int(img.size[1])
    buf = np.empty((h, w, 4), dtype=np.float32)
    img.pixels.foreach_get(buf.ravel())
    return buf[..., 0].copy()


def _acquire_v2_material(obj, slot_index, *, stage=None, require_existing_v2=False):
    """Acquire a private v2 material for ``slot_index`` respecting OBJECT vs DATA slot link mode.

    Never mutates a shared or unmanaged artist shader in-place: if the slot holds an existing
    material without ``angelo_hair_texture_v2``, derives a private copy preserving any
    ``angelo_hair_texture_v1`` metadata while leaving the original shader datablock intact.
    """
    mesh = obj.data
    old, _link = sops.get_slot_material(obj, slot_index)
    if require_existing_v2 and (old is None or tmath.TEXTURE_V2_PROP not in old):
        return None, slot_index

    if stage is not None:
        if old is not None and old in stage.owned_ids and old.users <= 1 and (tmath.TEXTURE_V2_PROP in old or require_existing_v2):
            mat = old
        elif old is not None:
            from .action_materials import derived_material
            from .hair_sculpt_extrude import unique_name
            mat = derived_material(
                stage, old, unique_name(bpy.data.materials, f"{obj.name[:32]}_HairV2"), "hair_texture_studio",
            )
            sops.set_slot_material(obj, slot_index, mat)
        else:
            mat = bpy.data.materials.new(f"{obj.name[:32]}_HairV2")
            stage.track_id(mat)
            if mat.node_tree is not None:
                stage.owned_ids.add(mat.node_tree)
            if len(obj.material_slots) == 0 and len(mesh.materials) == 0:
                mesh.materials.append(mat)
                slot_index = 0
            else:
                sops.set_slot_material(obj, slot_index, mat)
        return mat, slot_index

    if len(obj.material_slots) == 0 and len(mesh.materials) == 0:
        mat = bpy.data.materials.new(f"{obj.name}_HairV2")
        mesh.materials.append(mat)
        return mat, 0
    if old is None:
        mat = bpy.data.materials.new(f"{obj.name}_HairV2")
        sops.set_slot_material(obj, slot_index, mat)
        return mat, slot_index
    # Always copy if shared OR if converting an unmanaged custom material to v2 (keeps original untouched!)
    has_custom_surface = bool(
        old.use_nodes and old.node_tree is not None
        and any(not n.get("angelo_hair_v2_node") and n.type not in ("OUTPUT_MATERIAL", "BSDF_PRINCIPLED") for n in old.node_tree.nodes)
    )
    if old.users > 1 or (tmath.TEXTURE_V2_PROP not in old and has_custom_surface):
        mat = old.copy()
        mat.name = f"{old.name[:40]}_HairV2"
        sops.set_slot_material(obj, slot_index, mat)
        return mat, slot_index
    return old, slot_index


def _build_bvh_raycaster(obj):
    """Build fast C++ BVHTree raycaster in world space for inter-strand AO."""
    mesh = obj.data
    mw = obj.matrix_world
    verts = [mw @ v.co for v in mesh.vertices]
    polys = [tuple(p.vertices) for p in mesh.polygons]
    bvh = BVHTree.FromPolygons(verts, polys, all_triangles=False)

    def _cast(origin, direction, max_dist):
        loc, _nrm, _idx, dist = bvh.ray_cast(Vector(origin), Vector(direction), float(max_dist))
        return float(dist) if loc is not None else None

    return _cast


def _wire_shader_adapter(
    mat, adapter, uv_name, img_albedo, img_normal, img_spec, shadow_rgb, rim_rgb, *, cache_images=None, stage=None,
):
    """Wire typed Hair Texture v2 channels into Principled, Anime Highlight (5.3 NPR + Cycles), or VRM MToon."""
    mat.use_nodes = True
    tree = mat.node_tree
    # Remove prior v2 managed nodes first so stale EEVEE/Cycles dual outputs never linger across adapter switches.
    for n in list(tree.nodes):
        if n.get("angelo_hair_v2_node"):
            tree.nodes.remove(n)

    out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out is None:
        out = tree.nodes.new("ShaderNodeOutputMaterial")
        out.location = (640, 0)
    out.target = "ALL"

    def _tag(node, loc, slot_key=None):
        node["angelo_hair_v2_node"] = True
        if slot_key:
            node["angelo_hair_v2_slot"] = slot_key
        node.location = loc
        return node

    uv_node = _tag(tree.nodes.new("ShaderNodeUVMap"), (-720, 0))
    uv_node.uv_map = uv_name

    tex_alb = _tag(tree.nodes.new("ShaderNodeTexImage"), (-460, 220), "albedo")
    tex_alb.image = img_albedo
    tex_alb.label = "Hair Albedo"
    tree.links.new(uv_node.outputs["UV"], tex_alb.inputs["Vector"])

    tex_nrm = _tag(tree.nodes.new("ShaderNodeTexImage"), (-460, -240), "normal")
    tex_nrm.image = img_normal
    tex_nrm.label = "Hair Normal"
    tree.links.new(uv_node.outputs["UV"], tex_nrm.inputs["Vector"])

    nrm_map = _tag(tree.nodes.new("ShaderNodeNormalMap"), (-180, -240))
    nrm_map.uv_map = uv_name
    nrm_map.inputs["Strength"].default_value = 0.45
    tree.links.new(tex_nrm.outputs["Color"], nrm_map.inputs["Color"])

    tex_spec = _tag(tree.nodes.new("ShaderNodeTexImage"), (-460, -10), "spec_mask")
    tex_spec.image = img_spec
    tex_spec.label = "Hair Angel-Ring Spec Mask"
    tree.links.new(uv_node.outputs["UV"], tex_spec.inputs["Vector"])

    # Attach auxiliary bake-cache images as muted reference nodes so Blender's ID dependency graph
    # automatically preserves them across stage suspend/resume, commit, Undo, and .blend save/load!
    for idx_c, (ckey, cimg) in enumerate((cache_images or {}).items()):
        if cimg is None:
            continue
        cn = _tag(tree.nodes.new("ShaderNodeTexImage"), (-980, 220 - idx_c * 140), ckey)
        cn.image = cimg
        cn.label = f"Hair Cache {ckey}"
        cn.mute = True
        cn.hide = True

    adapter = str(adapter).upper()
    if adapter == "VRM_MTOON" and hasattr(mat, "angelo_vrm_mtoon"):
        cfg = mat.angelo_vrm_mtoon
        cfg.use_custom = True
        cfg.enabled = True
        if hasattr(cfg, "shade_color"):
            cfg.shade_color = tuple(shadow_rgb[:3])
        if hasattr(cfg, "parametric_rim_color"):
            cfg.parametric_rim_color = tuple(rim_rgb[:3])

    if adapter == "ANIME_HIGHLIGHT":
        # Cycles fallback: Principled BSDF + additive specular angel-ring sheen driven by SpecMask.
        out.target = "CYCLES"
        bsdf = _tag(tree.nodes.new("ShaderNodeBsdfPrincipled"), (100, -180))
        bsdf.inputs["Roughness"].default_value = 0.62
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.35
        tree.links.new(tex_alb.outputs["Color"], bsdf.inputs["Base Color"])
        tree.links.new(nrm_map.outputs["Normal"], bsdf.inputs["Normal"])

        sheen_emit = _tag(tree.nodes.new("ShaderNodeEmission"), (100, -440))
        sheen_emit.inputs["Color"].default_value = (rim_rgb[0], rim_rgb[1], rim_rgb[2], 1.0)
        spec_mul = _tag(tree.nodes.new("ShaderNodeMath"), (-160, -20))
        spec_mul.operation = "MULTIPLY"
        spec_mul.inputs[1].default_value = 0.28
        tree.links.new(tex_spec.outputs["Color"], spec_mul.inputs[0])
        tree.links.new(spec_mul.outputs["Value"], sheen_emit.inputs["Strength"])

        add_sh = _tag(tree.nodes.new("ShaderNodeAddShader"), (380, -240))
        tree.links.new(bsdf.outputs["BSDF"], add_sh.inputs[0])
        tree.links.new(sheen_emit.outputs["Emission"], add_sh.inputs[1])
        tree.links.new(add_sh.outputs["Shader"], out.inputs["Surface"])

        # EEVEE output: Blender 5.3 AngeloNPRStylized per-light node group driven by Hair Albedo, Normal & SpecMask.
        sh_lin = srgb_to_linear_rgba((shadow_rgb[0], shadow_rgb[1], shadow_rgb[2], 1.0))
        rim_lin = srgb_to_linear_rgba((rim_rgb[0], rim_rgb[1], rim_rgb[2], 1.0))
        npr_spec = _tag(tree.nodes.new("ShaderNodeMath"), (-160, 140))
        npr_spec.operation = "MULTIPLY"
        npr_spec.use_clamp = True
        npr_spec.inputs[1].default_value = 0.78
        tree.links.new(tex_spec.outputs["Color"], npr_spec.inputs[0])
        npr_group = instantiate_npr_group(
            tree, stage,
            values={
                "Shadow Color": sh_lin,
                "Shadow Floor": 0.66,
                "AO Factor": 1.0,
                "Shadow Threshold": 0.66,
                "Shadow Softness": 0.035,
                "Midtone Threshold": 0.82,
                "Midtone Strength": 0.26,
                "Terminator Color": default_terminator_linear(rim_lin, sh_lin),
                "Terminator Width": 0.06,
                "Terminator Strength": 0.30,
                "Cast Shadow Softness": 0.04,
                "Cast Shadow Threshold": 0.45,
                "Cast Shadow Crispness": 0.85,
                "Specular Color": rim_lin,
                "Specular Roughness": 0.26,
                "Specular Threshold": 0.42,
                "Specular Softness": 0.06,
                "Rim Color": rim_lin,
                "Rim Strength": 0.28,
                "Rim Threshold": 0.66,
                "Rim Softness": 0.06,
                "Rim Light Gating": 0.88,
            },
            links={
                "Base Color": tex_alb.outputs["Color"],
                "Specular Strength": npr_spec.outputs["Value"],
                "Normal": nrm_map.outputs["Normal"],
            },
            location=(240, 220),
            name=NPR_GROUP_NAME,
        )
        npr_group["angelo_hair_v2_node"] = True
        npr_group[NPR_GROUP_TAG] = True
        out_eevee = _tag(tree.nodes.new("ShaderNodeOutputMaterial"), (640, 220))
        out_eevee.name = out_eevee.label = "Material Output (EEVEE)"
        out_eevee.target = "EEVEE"
        out_eevee.is_active_output = True
        tree.links.new(npr_group.outputs["Shader"], out_eevee.inputs["Surface"])
    else:
        # Clean Principled BSDF (works identically for EEVEE Next, Cycles, glTF/FBX & VRM MToon viewport)
        bsdf = _tag(tree.nodes.new("ShaderNodeBsdfPrincipled"), (180, 60))
        tree.links.new(tex_alb.outputs["Color"], bsdf.inputs["Base Color"])
        tree.links.new(nrm_map.outputs["Normal"], bsdf.inputs["Normal"])
        # Drive roughness inversely from angel-ring spec mask (brighter spec mask -> glossier reflection)
        inv_r = _tag(tree.nodes.new("ShaderNodeMapRange"), (-160, -10))
        inv_r.inputs["From Min"].default_value = 0.0
        inv_r.inputs["From Max"].default_value = 1.0
        inv_r.inputs["To Min"].default_value = 0.72
        inv_r.inputs["To Max"].default_value = 0.24
        tree.links.new(tex_spec.outputs["Color"], inv_r.inputs["Value"])
        tree.links.new(inv_r.outputs["Result"], bsdf.inputs["Roughness"])
        if "Specular IOR Level" in bsdf.inputs:
            tree.links.new(tex_spec.outputs["Color"], bsdf.inputs["Specular IOR Level"])
        tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Sync Solid display color so viewport matches colorway even in Solid mode
    mat.diffuse_color = (rim_rgb[0] * 0.85, rim_rgb[1] * 0.85, rim_rgb[2] * 0.85, 1.0)


def _export_colorway_batch(obj, export_dir, *, slot_index=0, colorways=None):
    """Export complete PNG texture sets (Albedo per colorway + shared Normal/AO/SpecMask) + manifest."""
    sops.check_hair_mutation_policy(obj, POLICY_TEXTURE_V2, in_place=True, slot_index=slot_index)
    mat, _link = sops.get_slot_material(obj, slot_index)
    if mat is None or tmath.TEXTURE_V2_PROP not in mat:
        raise ValueError("hair_colorway_batch_export: bake Hair Texture Studio v2 on this material first")
    recipe = json.loads(mat[tmath.TEXTURE_V2_PROP])
    imgs = recipe["images"]
    c_idx = _read_scalar_image(imgs.get("color_index", ""), mat=mat, slot_key="color_index")
    if c_idx is None:
        raise ValueError("hair_colorway_batch_export: ColorIndex image missing")
    ao_map = _read_scalar_image(imgs.get("ao", ""), mat=mat, slot_key="ao")
    dir_map = _read_scalar_image(imgs.get("dir_light", ""), mat=mat, slot_key="dir_light")
    crown_map = _read_scalar_image(imgs.get("crown_pos", ""), mat=mat, slot_key="crown_pos")
    blush_map = _read_scalar_image(imgs.get("face_blush", ""), mat=mat, slot_key="face_blush")

    out_root = Path(export_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    keys = [str(k).upper() for k in (colorways or list(tmath.COLORWAY_PRESETS.keys()))]
    keys = [k for k in keys if k in tmath.COLORWAY_PRESETS]
    if not keys:
        keys = ["RAINY_BLUE", "SAKURA_PINK", "SAGE_MINT"]

    def _save_img(img_blk, target_path):
        old_path = img_blk.filepath_raw
        old_fmt = img_blk.file_format
        try:
            img_blk.file_format = "PNG"
            img_blk.filepath_raw = str(target_path)
            img_blk.save()
        finally:
            img_blk.filepath_raw = old_path
            img_blk.file_format = old_fmt

    shared_files = {}
    for ch in ("normal", "ao", "spec_mask"):
        blk = bpy.data.images.get(imgs.get(ch, ""))
        if blk is not None:
            fname = f"{obj.name}_{ch}.png"
            _save_img(blk, out_root / fname)
            shared_files[ch] = fname

    exported_variants = []
    temp_img = None
    try:
        h, w = int(c_idx.shape[0]), int(c_idx.shape[1])
        temp_img = bpy.data.images.new("__Angelo_ColorwayExportTmp__", width=w, height=h, alpha=True)
        temp_img.colorspace_settings.name = "sRGB"
        for key in keys:
            preset = tmath.COLORWAY_PRESETS[key]
            rgba, shadow_rgb, mid_rgb = tmath.apply_gradient_map_colorway(
                c_idx, preset["stops"],
                ao_map=ao_map, dir_light_map=dir_map, crown_map=crown_map,
                blush_map=blush_map, blush_rgb=tuple(recipe.get("blush_rgb", (1.0, 0.62, 0.56))),
                shadow_hsv_shift=preset["shadow_hsv_shift"],
            )
            temp_img.pixels.foreach_set(rgba.ravel())
            fname = f"{obj.name}_albedo_{key.lower()}.png"
            _save_img(temp_img, out_root / fname)
            exported_variants.append({
                "id": key,
                "label": preset["label"],
                "albedo": fname,
                "shadow_rgb": list(shadow_rgb),
                "mid_rgb": list(mid_rgb),
                "rim_rgb": list(preset["rim_rgb"]),
            })
    finally:
        if temp_img is not None:
            bpy.data.images.remove(temp_img)

    manifest = {
        "schema_version": 2,
        "object": obj.name,
        "material": mat.name,
        "resolution": recipe["resolution"],
        "shared_maps": shared_files,
        "colorways": exported_variants,
    }
    manifest_path = out_root / f"{obj.name}_colorways.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "action": "hair_colorway_batch_export",
        "object": obj.name,
        "export_dir": str(out_root),
        "manifest": str(manifest_path),
        "variant_count": len(exported_variants),
        "shared_maps": shared_files,
        "colorways": [v["id"] for v in exported_variants],
    }
