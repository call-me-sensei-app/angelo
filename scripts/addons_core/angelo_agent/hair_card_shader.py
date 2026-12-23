# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Hair-Card Packed Atlas Images, Portable Dual-Lobe glTF Shader & Debug Solid/Curve Materials."""

import hashlib
import json

import bpy
import numpy as np

from . import color_spaces
from .hair_card_encode_math import bake_hair_card_atlas, resolve_hair_palette_linear
from .hair_card_studio_spec import HAIR_CARD_ATLAS_PROP

HC_IMG_PROP = "angelo_hc_atlas_img"
HC_MAT_PROP = "angelo_hc_studio_mat"
HC_SLOT_PROP = "angelo_hc_slot"

# Process-local cache of raw rasterized strand buffers keyed by (resolution, seed) -> avoids re-rasterizing on color edits!
_RAW_ATLAS_CACHE = {}
_RAW_CACHE_MAX = 4


def _get_cached_atlas(resolution, seed, color_cfg):
    res = int(resolution)
    key = (res, int(seed))
    cached_raw = _RAW_ATLAS_CACHE.get(key)
    encoded, raw = bake_hair_card_atlas(resolution=res, seed=seed, color_cfg=color_cfg, cached_raw=cached_raw)
    if res <= 2048 and key not in _RAW_ATLAS_CACHE:
        if len(_RAW_ATLAS_CACHE) >= 2:
            _RAW_ATLAS_CACHE.pop(next(iter(_RAW_ATLAS_CACHE)))
        _RAW_ATLAS_CACHE[key] = raw
    return encoded


def atlas_full_digest(resolution, seed, color_cfg):
    payload = json.dumps({"res": int(resolution), "seed": int(seed), "color": color_cfg or {}}, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _pack_image(name, arr_hwc, *, srgb=False, stage=None, keep_images=None, on_alloc=None):
    """Write float32 ``(H, W, 3|4)`` array into a packed Blender 5.3 ``CHANNEL_PACKED`` image."""
    raw = np.nan_to_num(np.asarray(arr_hwc, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
    h, w = int(raw.shape[0]), int(raw.shape[1])
    if raw.shape[2] == 3:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[:, :, :3] = raw
    else:
        rgba = raw

    img = bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=False)
    if on_alloc is not None:
        on_alloc("image", img)
    img.alpha_mode = "CHANNEL_PACKED"
    if srgb:
        color_spaces.mark_srgb(img.colorspace_settings)
    else:
        color_spaces.mark_stored(img.colorspace_settings)
    img.pixels.foreach_set(np.clip(rgba, 0.0, 1.0).astype(np.float32).ravel())
    img.update()
    try:
        img.pack()
    except RuntimeError:
        pass
    img[HC_IMG_PROP] = True
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(img)
    if keep_images is not None:
        keep_images.append(img.name)
    return img


def _ensure_gltf_output_group(stage=None, on_alloc=None):
    """Ensure a stage-safe ``glTF Material Output`` ShaderNodeTree exists for ORM occlusionTexture export."""
    is_staged = stage is not None and hasattr(stage, "track_id")
    owned = getattr(stage, "owned_ids", ()) if is_staged else ()
    ng = next(
        (t for t in bpy.data.node_groups
         if t.bl_idname == "ShaderNodeTree"
         and t.name.lower().startswith("gltf material output")
         and any(getattr(s, "name", "") == "Occlusion" for s in t.interface.items_tree)
         and (not is_staged or t in owned)),
        None,
    )
    if ng is None:
        ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
        if on_alloc is not None:
            on_alloc("node_group", ng)
        ng.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        if is_staged:
            stage.track_id(ng)
    return ng


def build_hair_card_material(name, recipe, *, stage=None, keep_images=None, on_alloc=None):
    """Bake & pack multi-strip hair atlas and build verified Blender 5.3 + glTF 2.0 dual-lobe material.

    Verified glTF 2.0 round-trip in Blender 5.3.1:
    - ``alphaMode: MASK``, calibrated ``alphaCutoff``, ``doubleSided: true``
    - ``baseColorTexture`` * linear ``COLOR_0`` vertex AO/clump tint
    - ``normalTexture`` (root-shifted secondary lobe) + ``KHR_materials_clearcoat.clearcoatNormalTexture`` (tip-shifted primary lobe)
    - Shared ``ORM`` packed image for both ``occlusionTexture`` (R) and ``metallicRoughnessTexture`` (G/B)
    """
    res = int(recipe.get("atlas_resolution", 1024))
    seed = int(recipe.get("seed", 19))
    color_cfg = dict(recipe.get("color") or {})
    profile = str(recipe.get("shader_profile", "PORTABLE")).upper()
    digest = atlas_full_digest(res, seed, color_cfg)

    atlas = _get_cached_atlas(res, seed, color_cfg)
    cutoff = float(atlas["alpha_cutoff"])
    _root_l, mid_l, _tip_l = resolve_hair_palette_linear(color_cfg)

    stem = f"{name[:24]}_{digest[:6]}"
    im_bc = _pack_image(f"{stem}_BaseColor", atlas["basecolor_srgb_rgba"], srgb=True, stage=stage, keep_images=keep_images, on_alloc=on_alloc)
    im_n1 = _pack_image(f"{stem}_Normal", atlas["normal_rgb"], srgb=False, stage=stage, keep_images=keep_images, on_alloc=on_alloc)
    im_n2 = _pack_image(f"{stem}_CoatNormal", atlas["normal_coat_rgb"], srgb=False, stage=stage, keep_images=keep_images, on_alloc=on_alloc)
    im_orm = _pack_image(f"{stem}_ORM", atlas["orm_rgb"], srgb=False, stage=stage, keep_images=keep_images, on_alloc=on_alloc)

    mat = bpy.data.materials.new(name)
    if on_alloc is not None:
        on_alloc("material", mat)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.use_backface_culling = False
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    mat[HC_MAT_PROP] = "TEXTURED"
    mat[HAIR_CARD_ATLAS_PROP] = json.dumps({"maps": {"digest": digest, "res": res, "seed": seed, "cutoff": round(cutoff, 4)}}, separators=(",", ":"))

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (640, 120)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (300, 120)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Dual-lobe specular setup: tinted base specular (secondary colored lobe) + soft clearcoat (primary lobe)!
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.32
    if "Specular Tint" in bsdf.inputs:
        st_in = bsdf.inputs["Specular Tint"]
        if hasattr(st_in, "default_value") and hasattr(st_in.default_value, "__len__"):
            tint = np.clip(mid_l * 1.35 + 0.12, 0.18, 0.92)
            st_in.default_value = (float(tint[0]), float(tint[1]), float(tint[2]), 1.0)
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.08
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.45
    if "Coat IOR" in bsdf.inputs:
        bsdf.inputs["Coat IOR"].default_value = 1.50
    if profile == "BEAUTY":
        if "Anisotropic" in bsdf.inputs:
            bsdf.inputs["Anisotropic"].default_value = 0.55
        if "Anisotropic Rotation" in bsdf.inputs:
            bsdf.inputs["Anisotropic Rotation"].default_value = 0.25
        if "Sheen Weight" in bsdf.inputs:
            bsdf.inputs["Sheen Weight"].default_value = 0.18
        if "Sheen Roughness" in bsdf.inputs:
            bsdf.inputs["Sheen Roughness"].default_value = 0.48

    # BaseColor * VertexColor("Color") -> Base Color (exports cleanly as baseColorTexture + COLOR_0!)
    t_bc = nt.nodes.new("ShaderNodeTexImage")
    t_bc.name, t_bc.label, t_bc.image = "HC_BaseColor", "Hair BaseColor + Alpha", im_bc
    t_bc[HC_SLOT_PROP] = "BASE_COLOR"
    t_bc.location = (-460, 320)

    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = "Color"
    vc.location = (-460, 80)

    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 1.0
    mix.location = (-60, 260)
    nt.links.new(t_bc.outputs["Color"], mix.inputs[6])
    nt.links.new(vc.outputs["Color"], mix.inputs[7])
    nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])

    # Alpha -> Math(GREATER_THAN, calibrated_cutoff) -> BSDF Alpha (exports exact glTF alphaMode=MASK & alphaCutoff!)
    m_clip = nt.nodes.new("ShaderNodeMath")
    m_clip.operation = "GREATER_THAN"
    m_clip.inputs[1].default_value = cutoff
    m_clip.location = (-60, 40)
    nt.links.new(t_bc.outputs["Alpha"], m_clip.inputs[0])
    nt.links.new(m_clip.outputs["Value"], bsdf.inputs["Alpha"])

    # ORM packed texture: R -> glTF Material Output Occlusion, G -> Roughness, B -> Metallic (0.0)
    t_orm = nt.nodes.new("ShaderNodeTexImage")
    t_orm.name, t_orm.label, t_orm.image = "HC_ORM", "Hair ORM (AO/Rough/Metal)", im_orm
    t_orm[HC_SLOT_PROP] = "ORM"
    t_orm.location = (-460, -140)
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.location = (-160, -140)
    nt.links.new(t_orm.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

    gltf_grp = nt.nodes.new("ShaderNodeGroup")
    gltf_grp.node_tree = _ensure_gltf_output_group(stage=stage, on_alloc=on_alloc)
    gltf_grp.location = (300, -240)
    nt.links.new(sep.outputs["Red"], gltf_grp.inputs["Occlusion"])

    # Root-shifted secondary lobe normal map
    t_n1 = nt.nodes.new("ShaderNodeTexImage")
    t_n1.name, t_n1.label, t_n1.image = "HC_Normal", "Hair Normal (Secondary Lobe)", im_n1
    t_n1[HC_SLOT_PROP] = "NORMAL"
    t_n1.location = (-460, -380)
    nm1 = nt.nodes.new("ShaderNodeNormalMap")
    nm1.inputs["Strength"].default_value = 0.62
    nm1.location = (-60, -360)
    nt.links.new(t_n1.outputs["Color"], nm1.inputs["Color"])
    nt.links.new(nm1.outputs["Normal"], bsdf.inputs["Normal"])

    # Tip-shifted primary coat lobe normal map -> KHR_materials_clearcoat.clearcoatNormalTexture
    if "Coat Normal" in bsdf.inputs:
        t_n2 = nt.nodes.new("ShaderNodeTexImage")
        t_n2.name, t_n2.label, t_n2.image = "HC_CoatNormal", "Hair Coat Normal (Primary Lobe)", im_n2
        t_n2[HC_SLOT_PROP] = "COAT_NORMAL"
        t_n2.location = (-460, -620)
        nm2 = nt.nodes.new("ShaderNodeNormalMap")
        nm2.inputs["Strength"].default_value = 0.52
        nm2.location = (-60, -580)
        nt.links.new(t_n2.outputs["Color"], nm2.inputs["Color"])
        nt.links.new(nm2.outputs["Normal"], bsdf.inputs["Coat Normal"])

    mat.diffuse_color = (float(mid_l[0]), float(mid_l[1]), float(mid_l[2]), 1.0)
    mat.roughness = 0.48
    return mat, atlas


def build_solid_debug_material(name, *, stage=None, on_alloc=None):
    """Build matte pastel per-layer color-coded Solid card inspection material (never exported!)."""
    mat = bpy.data.materials.new(name)
    if on_alloc is not None:
        on_alloc("material", mat)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.use_backface_culling = False
    mat[HC_MAT_PROP] = "SOLID"
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (360, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (80, 0)
    bsdf.inputs["Roughness"].default_value = 0.62
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.18
    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = "SolidLayer"
    vc.location = (-220, 0)
    nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def build_accessory_material(name, hex_color, *, stage=None, on_alloc=None):
    """Build clean PBR material for anchored ponytail tie bands & flower pins."""
    from .hair_card_shade_math import hex_to_linear_rgb

    rgb = hex_to_linear_rgb(hex_color)
    mat = bpy.data.materials.new(name)
    if on_alloc is not None:
        on_alloc("material", mat)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
        bsdf.inputs["Roughness"].default_value = 0.34 if float(rgb.mean()) > 0.35 else 0.72
        if "Metallic" in bsdf.inputs and float(rgb[0]) > 0.55 and float(rgb[1]) > 0.40:
            bsdf.inputs["Metallic"].default_value = 0.25
    mat.diffuse_color = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
    return mat


def build_upgraded_mesh_to_hair_card_material(name, base_color, *, resolution=1024, seed=19, stage=None, keep_images=None, on_alloc=None):
    """Drop-in replacement for legacy Perlin-noise hair-card shader in ``mesh_to_hair_ops``."""
    bc = tuple(float(np.clip(c, 0.02, 0.96)) for c in (base_color or (0.18, 0.11, 0.07))[:3])
    # Convert linear base_color to sRGB root/tip hint so atlas preserves sampled hair color!
    srgb = [c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055 for c in bc]
    root_srgb = [max(0.02, c * 0.72) for c in srgb]
    tip_srgb = [min(0.96, c * 1.16) for c in srgb]
    recipe = {
        "atlas_resolution": int(resolution),
        "seed": int(seed),
        "shader_profile": "PORTABLE",
        "color": {"root_rgb": root_srgb, "tip_rgb": tip_srgb, "variation": 0.12},
    }
    mat, _atlas = build_hair_card_material(name, recipe, stage=stage, keep_images=keep_images, on_alloc=on_alloc)
    return mat
