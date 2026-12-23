# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & shader adapters for Pillar 3: Hair Texture v2 Studio & Colorway Batch Export.

Strictly preserves existing ``angelo_hair_texture_v1`` stacks untouched. Stores v2 recipes under
``angelo_hair_texture_v2``, packs external typed images (Albedo, Normal, AO, SpecMask, ColorIndex),
and wires them through real BSDF/toon shader adapters (Principled, Anime Highlight, VRM MToon).
"""

import json
from pathlib import Path

import bpy
import numpy as np

from . import (
    hair_sculpt_curve_ops as curve_ops,
    hair_strand_ops as sops,
    hair_strip_uv_math as uvmath,
    hair_texture_v2_math as tmath,
)
from .hair_strand_spec import POLICY_TEXTURE_V2
from .hair_texture_v2_ops_helpers import (  # noqa: F401
    _acquire_v2_material,
    _build_bvh_raycaster,
    _export_colorway_batch,
    _find_owned_slot_image,
    _read_scalar_image,
    _wire_shader_adapter,
    _write_packed_image,
)
from .ui_text import n_, rpt_

_LAST_RECEIPT = {}


def last_receipt():
    return dict(_LAST_RECEIPT)


def _set_receipt(data):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(data)


def run_hair_texture_studio(
    obj,
    *,
    head_obj=None,
    slot_index=0,
    resolution=1024,
    colorway="RAINY_BLUE",
    custom_stops=None,
    adapter="ANIME_HIGHLIGHT",
    seed=7,
    coarse_freq=22.0,
    fine_freq=88.0,
    contrast=0.28,
    edge_ink=0.22,
    relief=0.35,
    ao_samples=12,
    shadow_floor=0.52,
    crown_darken=0.18,
    blush_strength=0.22,
    blush_rgb=(1.0, 0.62, 0.56),
    angel_band_v=0.38,
    angel_band_width=0.16,
    base_sheen=0.18,
    uv_name="",
    stage=None,
):
    """Bake & wire full Hair Texture v2 typed channel set onto ``obj``'s material slot."""
    sops.check_hair_mutation_policy(obj, POLICY_TEXTURE_V2, in_place=True, slot_index=slot_index)
    mesh = obj.data
    if not mesh.uv_layers:
        raise ValueError(f"hair_texture_studio: '{obj.name}' has no UV map; run Rectify Hair Strip UVs first")
    uv_layer = mesh.uv_layers.get(uv_name) if uv_name else mesh.uv_layers.active
    if uv_layer is None:
        uv_layer = mesh.uv_layers.active

    mat, slot_index = _acquire_v2_material(obj, slot_index, stage=stage)

    res = max(256, min(4096, int(resolution)))
    analysis, verts, faces, face_uvs = sops.analyze_hair_object(obj, head_obj=head_obj, world_space=True, uv_name=uv_layer.name)

    # Infer per-strand UV bounding boxes from active UV map so fiber edge ink hugs every strip chart
    strand_boxes = {}
    for strand in analysis.strands:
        us, vs = [], []
        for fi in strand.face_indices:
            if face_uvs and fi < len(face_uvs):
                for u, v in face_uvs[fi]:
                    us.append(u)
                    vs.append(v)
        if us and vs and (max(us) - min(us) > 1e-4) and (max(vs) - min(vs) > 1e-4):
            strand_boxes[strand.strand_id] = (min(us), min(vs), max(us), max(vs))

    # 1. Procedural Anisotropic Fibers + Height + Tangent Normal
    color_index, height_map, normal_map = tmath.generate_anisotropic_fibers(
        res, res,
        seed=seed, coarse_freq=coarse_freq, fine_freq=fine_freq,
        contrast=contrast, edge_ink=edge_ink, relief=relief,
        strand_boxes=strand_boxes or None,
    )

    # 2. Angel-Ring Specular / Matcap Reflection Mask
    spec_mask = tmath.generate_angel_ring_spec_mask(
        res, res,
        band_v=angel_band_v, band_width=angel_band_width,
        base_sheen=base_sheen, seed=seed, strand_boxes=strand_boxes or None,
    )

    # 3. Toon-Safe Soft Lighting Bake (C++ BVH vertex AO + Directional + Crown Position)
    raycast_fn = _build_bvh_raycaster(obj)
    bake = tmath.compute_vertex_soft_bake(
        verts, faces,
        head_center=analysis.head_center, head_radii=analysis.head_radii,
        ao_samples=ao_samples, shadow_floor=shadow_floor, crown_darken=crown_darken,
        raycast_fn=raycast_fn,
    )
    ao_map = tmath.rasterize_vertex_scalar_to_uv(res, faces, face_uvs, bake["ao"], default_val=1.0)
    dir_map = tmath.rasterize_vertex_scalar_to_uv(res, faces, face_uvs, bake["dir_light"], default_val=1.0)
    crown_map = tmath.rasterize_vertex_scalar_to_uv(res, faces, face_uvs, bake["crown_pos"], default_val=1.0)

    # 4. Warm Face-Proximity Blush (front bangs/sides only, zero nape tint)
    blush_v = tmath.compute_face_blush_weights(verts, analysis, strength=blush_strength)
    blush_map = tmath.rasterize_vertex_scalar_to_uv(res, faces, face_uvs, blush_v, default_val=0.0)

    # 5. Gradient-Map Colorway Evaluation
    preset_key = str(colorway).upper()
    preset = tmath.COLORWAY_PRESETS.get(preset_key, tmath.COLORWAY_PRESETS["RAINY_BLUE"])
    stops = custom_stops if custom_stops else preset["stops"]
    hsv_shift = preset["shadow_hsv_shift"]
    rim_rgb = preset["rim_rgb"]

    albedo_rgba, shadow_rgb, mid_rgb = tmath.apply_gradient_map_colorway(
        color_index, stops,
        ao_map=ao_map, dir_light_map=dir_map, crown_map=crown_map,
        blush_map=blush_map, blush_rgb=blush_rgb, shadow_hsv_shift=hsv_shift,
    )

    # 6. Pack external images with exact color spaces (never clobber unrelated images by name)
    prefix = f"{mat.name[:32]}"
    img_albedo = _write_packed_image(f"{prefix}_Albedo", albedo_rgba, colorspace="sRGB", stage=stage, owned_img=_find_owned_slot_image(mat, "albedo"))
    img_normal = _write_packed_image(f"{prefix}_Normal", normal_map, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "normal"))
    img_ao = _write_packed_image(f"{prefix}_AO", ao_map, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "ao"))
    img_spec = _write_packed_image(f"{prefix}_SpecMask", spec_mask, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "spec_mask"))
    img_idx = _write_packed_image(f"{prefix}_ColorIndex", color_index, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "color_index"))
    img_dir = _write_packed_image(f"{prefix}_DirLight", dir_map, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "dir_light"))
    img_crown = _write_packed_image(f"{prefix}_CrownPos", crown_map, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "crown_pos"))
    img_blush = _write_packed_image(f"{prefix}_FaceBlush", blush_map, colorspace="Non-Color", stage=stage, owned_img=_find_owned_slot_image(mat, "face_blush"))

    _wire_shader_adapter(
        mat, adapter, uv_layer.name, img_albedo, img_normal, img_spec, shadow_rgb, rim_rgb,
        cache_images={
            "ao": img_ao,
            "color_index": img_idx,
            "dir_light": img_dir,
            "crown_pos": img_crown,
            "face_blush": img_blush,
        },
        stage=stage,
    )

    # Persist versioned v2 recipe metadata (leaving angelo_hair_texture_v1 intact!)
    recipe = {
        "schema_version": 2,
        "uv_map": uv_layer.name,
        "resolution": res,
        "adapter": str(adapter).upper(),
        "colorway": preset_key,
        "shadow_rgb": list(shadow_rgb),
        "mid_rgb": list(mid_rgb),
        "rim_rgb": list(rim_rgb),
        "blush_rgb": [float(c) for c in blush_rgb[:3]],
        "images": {
            "albedo": img_albedo.name,
            "normal": img_normal.name,
            "ao": img_ao.name,
            "spec_mask": img_spec.name,
            "color_index": img_idx.name,
            "dir_light": img_dir.name,
            "crown_pos": img_crown.name,
            "face_blush": img_blush.name,
        },
        "params": {
            "seed": int(seed), "coarse_freq": float(coarse_freq), "fine_freq": float(fine_freq),
            "contrast": float(contrast), "edge_ink": float(edge_ink), "relief": float(relief),
            "ao_samples": int(ao_samples), "shadow_floor": float(shadow_floor),
            "crown_darken": float(crown_darken), "blush_strength": float(blush_strength),
        },
    }
    mat[tmath.TEXTURE_V2_PROP] = json.dumps(recipe, separators=(",", ":"))

    # Quality metrics verification
    nrm_xyz = normal_map * 2.0 - 1.0
    nrm_len_err = float(np.max(np.abs(np.linalg.norm(nrm_xyz, axis=-1) - 1.0)))
    receipt = {
        "action": "hair_texture_studio",
        "object": obj.name,
        "material": mat.name,
        "uv_map": uv_layer.name,
        "resolution": res,
        "adapter": recipe["adapter"],
        "colorway": preset_key,
        "shadow_rgb": list(shadow_rgb),
        "mid_rgb": list(mid_rgb),
        "images": recipe["images"],
        "normal_len_err_max": round(nrm_len_err, 6),
        "nan_count": int(np.isnan(albedo_rgba).sum() + np.isnan(normal_map).sum() + np.isnan(spec_mask).sum()),
    }
    _set_receipt(receipt)
    return receipt


def run_hair_colorway_switch(obj, *, slot_index=0, colorway="SAKURA_PINK", custom_stops=None, stage=None):
    """Instantly recolor a v2 Hair Texture material via Gradient Map without rebaking AO or Normals."""
    sops.check_hair_mutation_policy(obj, POLICY_TEXTURE_V2, in_place=True, slot_index=slot_index)
    mat, slot_index = _acquire_v2_material(obj, slot_index, stage=stage, require_existing_v2=True)
    if mat is None or tmath.TEXTURE_V2_PROP not in mat:
        raise ValueError("hair_colorway_switch: bake Hair Texture Studio v2 on this material first")
    recipe = json.loads(mat[tmath.TEXTURE_V2_PROP])
    imgs = recipe["images"]
    c_idx = _read_scalar_image(imgs.get("color_index", ""), mat=mat, slot_key="color_index")
    if c_idx is None:
        raise ValueError("hair_colorway_switch: ColorIndex image missing; re-run Hair Texture Studio")
    ao_map = _read_scalar_image(imgs.get("ao", ""), mat=mat, slot_key="ao")
    dir_map = _read_scalar_image(imgs.get("dir_light", ""), mat=mat, slot_key="dir_light")
    crown_map = _read_scalar_image(imgs.get("crown_pos", ""), mat=mat, slot_key="crown_pos")
    blush_map = _read_scalar_image(imgs.get("face_blush", ""), mat=mat, slot_key="face_blush")

    preset_key = str(colorway).upper()
    preset = tmath.COLORWAY_PRESETS.get(preset_key, tmath.COLORWAY_PRESETS["RAINY_BLUE"])
    stops = custom_stops if custom_stops else preset["stops"]
    rgba, shadow_rgb, mid_rgb = tmath.apply_gradient_map_colorway(
        c_idx, stops,
        ao_map=ao_map, dir_light_map=dir_map, crown_map=crown_map,
        blush_map=blush_map, blush_rgb=tuple(recipe.get("blush_rgb", (1.0, 0.62, 0.56))),
        shadow_hsv_shift=preset["shadow_hsv_shift"],
    )
    img_albedo = _write_packed_image(
        f"{mat.name[:32]}_Albedo_{preset_key}", rgba, colorspace="sRGB",
        stage=stage, owned_img=_find_owned_slot_image(mat, "albedo"),
    )
    imgs["albedo"] = img_albedo.name
    if mat.node_tree is not None:
        from .anime_char_shaders import srgb_to_linear_rgba
        from .anime_npr_shader_group import NPR_GROUP_TAG, default_terminator_linear
        sh_lin = srgb_to_linear_rgba((shadow_rgb[0], shadow_rgb[1], shadow_rgb[2], 1.0))
        rim_s = preset["rim_rgb"]
        rim_lin = srgb_to_linear_rgba((rim_s[0], rim_s[1], rim_s[2], 1.0))
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.label == "Hair Albedo":
                node.image = img_albedo
            elif node.type == "GROUP" and node.get(NPR_GROUP_TAG):
                if "Shadow Color" in node.inputs:
                    node.inputs["Shadow Color"].default_value = sh_lin
                if "Terminator Color" in node.inputs:
                    node.inputs["Terminator Color"].default_value = default_terminator_linear(rim_lin, sh_lin)
                if "Specular Color" in node.inputs:
                    node.inputs["Specular Color"].default_value = rim_lin
                if "Rim Color" in node.inputs:
                    node.inputs["Rim Color"].default_value = rim_lin
    recipe["colorway"] = preset_key
    recipe["shadow_rgb"] = list(shadow_rgb)
    recipe["mid_rgb"] = list(mid_rgb)
    recipe["rim_rgb"] = list(preset["rim_rgb"])
    mat[tmath.TEXTURE_V2_PROP] = json.dumps(recipe, separators=(",", ":"))
    mat.diffuse_color = (mid_rgb[0], mid_rgb[1], mid_rgb[2], 1.0)
    if hasattr(mat, "angelo_vrm_mtoon") and mat.angelo_vrm_mtoon.enabled:
        mat.angelo_vrm_mtoon.shade_color = tuple(shadow_rgb[:3])
    receipt = {
        "action": "hair_colorway_switch",
        "object": obj.name,
        "material": mat.name,
        "colorway": preset_key,
        "shadow_rgb": list(shadow_rgb),
        "mid_rgb": list(mid_rgb),
    }
    _set_receipt(receipt)
    return receipt


def run_hair_colorway_batch_export(obj, export_dir, *, slot_index=0, colorways=None):
    """Export complete PNG texture sets (Albedo per colorway + shared Normal/AO/SpecMask) + manifest."""
    receipt = _export_colorway_batch(obj, export_dir, slot_index=slot_index, colorways=colorways)
    _set_receipt(receipt)
    return receipt


# ---------------------------------------------------------------------------
# Blender Operators
# ---------------------------------------------------------------------------

COLORWAY_ITEMS = tuple((k, v["label"], "") for k, v in tmath.COLORWAY_PRESETS.items())
ADAPTER_ITEMS = (
    ("ANIME_HIGHLIGHT", n_("Anime Highlight"), n_("Principled BSDF with SpecMask angel-ring sheen")),
    ("PRINCIPLED", n_("Principled PBR"), n_("Standard Principled BSDF for EEVEE/Cycles/glTF")),
    ("VRM_MTOON", n_("VRM MToon"), n_("Sync shade and rim colors to VRM MToon metadata")),
)


class ANGELO_OT_hair_texture_studio_bake(bpy.types.Operator):
    bl_idname = "angelo.hair_texture_studio_bake"
    bl_label = "Bake Hair Texture Studio (v2)"
    bl_description = "Generate multi-scale anisotropic fibers, tangent normal, toon-safe AO/Light/Crown bake, face blush, angel-ring mask, and gradient colorway"
    bl_options = {"REGISTER", "UNDO"}

    resolution: bpy.props.EnumProperty(
        name="Resolution",
        items=(("512", "512", ""), ("1024", "1024", ""), ("2048", "2048", "")),
        default="1024",
    )
    colorway: bpy.props.EnumProperty(name="Colorway", items=COLORWAY_ITEMS, default="RAINY_BLUE")
    adapter: bpy.props.EnumProperty(name="Shader Adapter", items=ADAPTER_ITEMS, default="ANIME_HIGHLIGHT")
    seed: bpy.props.IntProperty(name="Fiber Seed", default=7, min=0, max=65535)
    shadow_floor: bpy.props.FloatProperty(name="Toon Shadow Floor", default=0.52, min=0.0, max=0.92)
    blush_strength: bpy.props.FloatProperty(name="Face Warm Blush", default=0.22, min=0.0, max=0.75)
    relief: bpy.props.FloatProperty(name="Fiber Normal Relief", default=0.35, min=0.0, max=1.0)
    edge_ink: bpy.props.FloatProperty(name="Strand Edge Ink", default=0.22, min=0.0, max=0.75)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        try:
            receipt = run_hair_texture_studio(
                obj, head_obj=head, slot_index=obj.active_material_index,
                resolution=int(self.resolution), colorway=self.colorway, adapter=self.adapter,
                seed=self.seed, shadow_floor=self.shadow_floor, blush_strength=self.blush_strength,
                relief=self.relief, edge_ink=self.edge_ink,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Baked Hair Texture v2 ({res}px, {colorway}) on {mat}",
                 res=receipt["resolution"], colorway=receipt["colorway"], mat=receipt["material"]),
        )
        return {"FINISHED"}


class ANGELO_OT_hair_colorway_switch(bpy.types.Operator):
    bl_idname = "angelo.hair_colorway_switch"
    bl_label = "Switch Hair Colorway"
    bl_description = "Instantly recolor Hair Texture v2 using a non-destructive Gradient Map and matched toon shadow color"
    bl_options = {"REGISTER", "UNDO"}

    colorway: bpy.props.EnumProperty(name="Colorway", items=COLORWAY_ITEMS, default="SAKURA_PINK")

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        try:
            receipt = run_hair_colorway_switch(obj, slot_index=obj.active_material_index, colorway=self.colorway)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Switched {mat} to colorway {cw}", mat=receipt["material"], cw=receipt["colorway"]))
        return {"FINISHED"}


class ANGELO_OT_hair_colorway_batch_export(bpy.types.Operator):
    bl_idname = "angelo.hair_colorway_batch_export"
    bl_label = "Batch Export Hair Colorways"
    bl_description = "Export PNG texture sets and matched shadow manifest for all Hair Colorway variants"
    bl_options = {"REGISTER"}

    directory: bpy.props.StringProperty(name="Export Folder", subtype="DIR_PATH", default="")

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def invoke(self, context, _event):
        if not self.directory:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        out_dir = bpy.path.abspath(self.directory) if self.directory else str(Path(bpy.app.tempdir) / f"{obj.name}_colorways")
        try:
            receipt = run_hair_colorway_batch_export(obj, out_dir, slot_index=obj.active_material_index)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Exported {n} colorways to {path}", n=receipt["variant_count"], path=receipt["export_dir"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_hair_texture_studio_bake,
    ANGELO_OT_hair_colorway_switch,
    ANGELO_OT_hair_colorway_batch_export,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
