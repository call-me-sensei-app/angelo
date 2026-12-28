# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenPBR / Portable glTF 2.0 & Stylized NPR material builders for TreeGen Native parts, soil & water."""

import bpy
import numpy as np

from ... import color_spaces


def _pack_rgba_u8(name, arr_u8, *, is_data=False):
    """Pack a bottom-up (H, W, 4) uint8 array into a Blender Image via fast NumPy foreach_set."""
    if arr_u8 is None:
        return None
    h, w = int(arr_u8.shape[0]), int(arr_u8.shape[1])
    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    if is_data:
        color_spaces.mark_stored(img.colorspace_settings)
    else:
        color_spaces.mark_srgb(img.colorspace_settings)
    img.alpha_mode = "STRAIGHT"
    flat = (arr_u8.astype(np.float32) * np.float32(1.0 / 255.0)).reshape(-1)
    img.pixels.foreach_set(flat)
    img.pack()
    return img


def _ensure_gltf_ao_output(nt):
    """Return a glTF Material Output node group socket for ORM Occlusion so glTF 2.0 exports ORM cleanly."""
    group_name = "glTF Material Output"
    ng = bpy.data.node_groups.get(group_name)
    if ng is None:
        ng = bpy.data.node_groups.new(group_name, "ShaderNodeTree")
        ng.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    node = nt.nodes.new("ShaderNodeGroup")
    node.node_tree = ng
    node.location = (520, -260)
    return node


def build_part_material(name, part, *, shader_mode="PORTABLE"):
    """Build a Portable glTF 2.0 / OpenPBR or Stylized botanical material for one TreeGen part."""
    is_leaf = bool(part.get("is_leaf"))
    suffix = "LeafMat" if is_leaf else "WoodMat"
    mat = bpy.data.materials.new(name=f"{name}_{suffix}")
    mat.use_nodes = True
    mat.use_backface_culling = not is_leaf
    if is_leaf and hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (840, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (60, 120)
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = float(part.get("ior", 1.5))
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.35 if is_leaf else 0.45

    # Vertex color attribute (linear FLOAT_COLOR, may exceed 1.0).
    vcol = nt.nodes.new("ShaderNodeAttribute")
    vcol.attribute_name = "Col"
    vcol.location = (-580, 420)

    col_img = _pack_rgba_u8(f"{name}_{suffix}_Color", part.get("base_color"), is_data=False)
    nrm_img = _pack_rgba_u8(f"{name}_{suffix}_Normal", part.get("normal"), is_data=True)
    orm_img = _pack_rgba_u8(f"{name}_{suffix}_ORM", part.get("orm"), is_data=True)
    sct_img = _pack_rgba_u8(f"{name}_{suffix}_Scatter", part.get("scatter"), is_data=False)

    tex_col = None
    if col_img is not None:
        tex_col = nt.nodes.new("ShaderNodeTexImage")
        tex_col.image = col_img
        tex_col.location = (-580, 180)
        mix_mul = nt.nodes.new("ShaderNodeMix")
        mix_mul.data_type = "RGBA"
        mix_mul.blend_type = "MULTIPLY"
        mix_mul.clamp_result = False
        mix_mul.inputs["Factor"].default_value = 1.0
        mix_mul.location = (-240, 240)
        nt.links.new(tex_col.outputs["Color"], mix_mul.inputs[6])
        nt.links.new(vcol.outputs["Color"], mix_mul.inputs[7])
        nt.links.new(mix_mul.outputs[2], bsdf.inputs["Base Color"])
        # Viewport solid fallback swatch.
        fg = part["base_color"][:, :, 3] >= 128
        rgb_mean = (part["base_color"][:, :, :3][fg].mean(axis=0) / 255.0) if fg.any() else np.array([0.28, 0.42, 0.22])
        mat.diffuse_color = (float(rgb_mean[0]), float(rgb_mean[1]), float(rgb_mean[2]), 1.0)
    else:
        nt.links.new(vcol.outputs["Color"], bsdf.inputs["Base Color"])
        mat.diffuse_color = (0.26, 0.46, 0.20, 1.0) if is_leaf else (0.34, 0.24, 0.16, 1.0)

    mode = str(shader_mode or "PORTABLE").upper()
    if orm_img is not None:
        tex_orm = nt.nodes.new("ShaderNodeTexImage")
        tex_orm.image = orm_img
        tex_orm.location = (-580, -100)
        sep = nt.nodes.new("ShaderNodeSeparateColor")
        sep.location = (-240, -60)
        nt.links.new(tex_orm.outputs["Color"], sep.inputs["Color"])
        if mode != "STYLIZED":
            nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
            nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
        gltf_ao = _ensure_gltf_ao_output(nt)
        nt.links.new(sep.outputs["Red"], gltf_ao.inputs["Occlusion"])
    else:
        bsdf.inputs["Roughness"].default_value = 0.58 if is_leaf else 0.78

    nrm_out = None
    if nrm_img is not None:
        tex_nrm = nt.nodes.new("ShaderNodeTexImage")
        tex_nrm.image = nrm_img
        tex_nrm.location = (-580, -380)
        nrm_map = nt.nodes.new("ShaderNodeNormalMap")
        nrm_map.location = (-240, -320)
        nrm_map.inputs["Strength"].default_value = 0.85 if not is_leaf else 0.65
        nt.links.new(tex_nrm.outputs["Color"], nrm_map.inputs["Color"])
        nt.links.new(nrm_map.outputs["Normal"], bsdf.inputs["Normal"])
        nrm_out = nrm_map.outputs["Normal"]

    if mode == "STYLIZED":
        # Stylized cel/Ghibli botanical shading: soft matte roughness + saturated backlit canopy bounce.
        bsdf.inputs["Roughness"].default_value = 0.85
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.12
        if is_leaf and tex_col is not None:
            trans = nt.nodes.new("ShaderNodeBsdfTranslucent")
            trans.location = (60, -240)
            if sct_img is not None:
                tex_s = nt.nodes.new("ShaderNodeTexImage")
                tex_s.image = sct_img
                tex_s.location = (-580, -640)
                nt.links.new(tex_s.outputs["Color"], trans.inputs["Color"])
            else:
                nt.links.new(tex_col.outputs["Color"], trans.inputs["Color"])
            if nrm_out is not None:
                nt.links.new(nrm_out, trans.inputs["Normal"])
            mix_surf = nt.nodes.new("ShaderNodeMixShader")
            mix_surf.location = (360, 0)
            mix_surf.inputs["Fac"].default_value = 0.34
            nt.links.new(bsdf.outputs["BSDF"], mix_surf.inputs[1])
            nt.links.new(trans.outputs["BSDF"], mix_surf.inputs[2])
            _wire_alpha_cutout(nt, tex_col, bsdf, mix_surf.outputs["Shader"], out)
        else:
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return mat

    # PORTABLE / OpenPBR mode: backlit leaf translucency mixed BEFORE crisp alpha cutout (zero dark bleed),
    # while Math(ROUND) also feeds Principled BSDF Alpha so Blender's glTF 2.0 exporter emits alphaMode=MASK.
    if is_leaf and tex_col is not None:
        if sct_img is not None:
            tex_s = nt.nodes.new("ShaderNodeTexImage")
            tex_s.image = sct_img
            tex_s.location = (-580, -640)
            trans = nt.nodes.new("ShaderNodeBsdfTranslucent")
            trans.location = (60, -240)
            nt.links.new(tex_s.outputs["Color"], trans.inputs["Color"])
            if nrm_out is not None:
                nt.links.new(nrm_out, trans.inputs["Normal"])
            mix_surf = nt.nodes.new("ShaderNodeMixShader")
            mix_surf.location = (360, 0)
            nt.links.new(tex_s.outputs["Alpha"], mix_surf.inputs["Fac"])
            nt.links.new(bsdf.outputs["BSDF"], mix_surf.inputs[1])
            nt.links.new(trans.outputs["BSDF"], mix_surf.inputs[2])
            _wire_alpha_cutout(nt, tex_col, bsdf, mix_surf.outputs["Shader"], out)
        else:
            thresh = nt.nodes.new("ShaderNodeMath")
            thresh.operation = "ROUND"
            thresh.location = (-240, 60)
            nt.links.new(tex_col.outputs["Alpha"], thresh.inputs[0])
            nt.links.new(thresh.outputs["Value"], bsdf.inputs["Alpha"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    else:
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _wire_alpha_cutout(nt, tex_col, bsdf, surface_socket, out):
    """Apply crisp >=0.5 alpha mask via Math(ROUND) for BOTH Cycles/EEVEE cutout and glTF 2.0 alphaMode=MASK."""
    thresh = nt.nodes.new("ShaderNodeMath")
    thresh.operation = "ROUND"
    thresh.location = (340, 240)
    nt.links.new(tex_col.outputs["Alpha"], thresh.inputs[0])
    nt.links.new(thresh.outputs["Value"], bsdf.inputs["Alpha"])

    transparent = nt.nodes.new("ShaderNodeBsdfTransparent")
    transparent.location = (340, 100)

    mix_alpha = nt.nodes.new("ShaderNodeMixShader")
    mix_alpha.location = (600, 40)
    nt.links.new(thresh.outputs["Value"], mix_alpha.inputs["Fac"])
    nt.links.new(transparent.outputs["BSDF"], mix_alpha.inputs[1])
    nt.links.new(surface_socket, mix_alpha.inputs[2])
    nt.links.new(mix_alpha.outputs["Shader"], out.inputs["Surface"])


def build_soil_material(name, part, *, wetness=0.0):
    """Build a seamless tiling PBR soil material with AO, Roughness, Normal, Height & wetness darkening."""
    mat = bpy.data.materials.new(name=f"{name}_SoilMat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (760, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (320, 40)

    col_img = _pack_rgba_u8(f"{name}_Soil_Color", part.get("base_color"), is_data=False)
    nrm_img = _pack_rgba_u8(f"{name}_Soil_Normal", part.get("normal"), is_data=True)
    orm_img = _pack_rgba_u8(f"{name}_Soil_ORM", part.get("orm"), is_data=True)
    wet_img = _pack_rgba_u8(f"{name}_Soil_Wet", part.get("scatter"), is_data=False)

    wet_val = max(0.0, min(1.0, float(wetness)))
    wet_node = None
    tex_w = None
    if wet_img is not None:
        wet_node = nt.nodes.new("ShaderNodeValue")
        wet_node.label = "Soil Wetness"
        wet_node.outputs[0].default_value = wet_val
        wet_node.location = (-460, 420)
        tex_w = nt.nodes.new("ShaderNodeTexImage")
        tex_w.image = wet_img
        tex_w.location = (-460, 20)

    if col_img is not None:
        tex_c = nt.nodes.new("ShaderNodeTexImage")
        tex_c.image = col_img
        tex_c.location = (-460, 260)
        if tex_w is not None and wet_node is not None:
            mix_w = nt.nodes.new("ShaderNodeMix")
            mix_w.data_type = "RGBA"
            mix_w.location = (-60, 180)
            nt.links.new(wet_node.outputs[0], mix_w.inputs["Factor"])
            nt.links.new(tex_c.outputs["Color"], mix_w.inputs[6])
            nt.links.new(tex_w.outputs["Color"], mix_w.inputs[7])
            nt.links.new(mix_w.outputs[2], bsdf.inputs["Base Color"])
        else:
            nt.links.new(tex_c.outputs["Color"], bsdf.inputs["Base Color"])
    if orm_img is not None:
        tex_o = nt.nodes.new("ShaderNodeTexImage")
        tex_o.image = orm_img
        tex_o.location = (-460, -240)
        sep = nt.nodes.new("ShaderNodeSeparateColor")
        sep.location = (-160, -200)
        nt.links.new(tex_o.outputs["Color"], sep.inputs["Color"])
        if tex_w is not None and wet_node is not None:
            # Wet soil pores drop roughness proportionally to water-holding porosity (tex_w.Alpha * wetness).
            wet_hold = nt.nodes.new("ShaderNodeMath")
            wet_hold.operation = "MULTIPLY"
            wet_hold.location = (-140, -20)
            nt.links.new(wet_node.outputs[0], wet_hold.inputs[0])
            nt.links.new(tex_w.outputs["Alpha"], wet_hold.inputs[1])
            mix_r = nt.nodes.new("ShaderNodeMix")
            mix_r.data_type = "FLOAT"
            mix_r.location = (80, -140)
            mix_r.inputs[3].default_value = 0.22
            nt.links.new(wet_hold.outputs["Value"], mix_r.inputs["Factor"])
            nt.links.new(sep.outputs["Green"], mix_r.inputs[2])
            nt.links.new(mix_r.outputs[0], bsdf.inputs["Roughness"])
        else:
            nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
        nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
        gltf_ao = _ensure_gltf_ao_output(nt)
        nt.links.new(sep.outputs["Red"], gltf_ao.inputs["Occlusion"])
    if nrm_img is not None:
        tex_n = nt.nodes.new("ShaderNodeTexImage")
        tex_n.image = nrm_img
        tex_n.location = (-460, -500)
        nrm_m = nt.nodes.new("ShaderNodeNormalMap")
        nrm_m.location = (-80, -460)
        nt.links.new(tex_n.outputs["Color"], nrm_m.inputs["Color"])
        nt.links.new(nrm_m.outputs["Normal"], bsdf.inputs["Normal"])

    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def build_water_material(name, part):
    """Build a tiling Phillips/Tessendorf ocean water PBR material (waves, foam, subsurface crest scatter)."""
    mat = bpy.data.materials.new(name=f"{name}_OceanMat")
    mat.use_nodes = True
    mat.diffuse_color = (0.04, 0.16, 0.24, 1.0)
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (820, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (360, 80)
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = float(part.get("ior", 1.333))
    if "Specular IOR Level" in bsdf.inputs:
        # F0 = 0.02 for water (IOR 1.333) maps to Specular IOR Level = F0 / 0.08 = 0.25.
        bsdf.inputs["Specular IOR Level"].default_value = 0.25

    foam_img = _pack_rgba_u8(f"{name}_Water_Foam", part.get("base_color"), is_data=False)
    nrm_img = _pack_rgba_u8(f"{name}_Water_Normal", part.get("normal"), is_data=True)
    orm_img = _pack_rgba_u8(f"{name}_Water_ORM", part.get("orm"), is_data=True)
    sct_img = _pack_rgba_u8(f"{name}_Water_Scatter", part.get("scatter"), is_data=False)

    # Blend deep water/crest scatter with whitecap foam using foam alpha.
    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.location = (20, 220)
    mix_col.inputs[6].default_value = (0.02, 0.11, 0.18, 1.0)
    if sct_img is not None:
        tex_s = nt.nodes.new("ShaderNodeTexImage")
        tex_s.image = sct_img
        tex_s.location = (-520, 420)
        mix_deep = nt.nodes.new("ShaderNodeMix")
        mix_deep.data_type = "RGBA"
        mix_deep.location = (-220, 340)
        mix_deep.inputs[6].default_value = (0.015, 0.08, 0.14, 1.0)
        nt.links.new(tex_s.outputs["Alpha"], mix_deep.inputs["Factor"])
        nt.links.new(tex_s.outputs["Color"], mix_deep.inputs[7])
        nt.links.new(mix_deep.outputs[2], mix_col.inputs[6])
    tex_f = None
    if foam_img is not None:
        tex_f = nt.nodes.new("ShaderNodeTexImage")
        tex_f.image = foam_img
        tex_f.location = (-520, 140)
        nt.links.new(tex_f.outputs["Alpha"], mix_col.inputs["Factor"])
        nt.links.new(tex_f.outputs["Color"], mix_col.inputs[7])
    nt.links.new(mix_col.outputs[2], bsdf.inputs["Base Color"])

    if orm_img is not None:
        tex_o = nt.nodes.new("ShaderNodeTexImage")
        tex_o.image = orm_img
        tex_o.location = (-520, -140)
        sep = nt.nodes.new("ShaderNodeSeparateColor")
        sep.location = (-160, -120)
        nt.links.new(tex_o.outputs["Color"], sep.inputs["Color"])
        if tex_f is not None:
            # Open water stays glossy (~0.04) while breaking whitecap foam becomes matte (~0.68).
            mix_r = nt.nodes.new("ShaderNodeMix")
            mix_r.data_type = "FLOAT"
            mix_r.location = (80, -80)
            mix_r.inputs[3].default_value = 0.68
            nt.links.new(tex_f.outputs["Alpha"], mix_r.inputs["Factor"])
            nt.links.new(sep.outputs["Green"], mix_r.inputs[2])
            nt.links.new(mix_r.outputs[0], bsdf.inputs["Roughness"])
        else:
            nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
        disp = nt.nodes.new("ShaderNodeDisplacement")
        disp.location = (540, -240)
        disp.inputs["Scale"].default_value = 0.25
        nt.links.new(tex_o.outputs["Alpha"], disp.inputs["Height"])
        nt.links.new(disp.outputs["Displacement"], out.inputs["Displacement"])
    else:
        bsdf.inputs["Roughness"].default_value = 0.06

    if nrm_img is not None:
        tex_n = nt.nodes.new("ShaderNodeTexImage")
        tex_n.image = nrm_img
        tex_n.location = (-520, -420)
        nrm_m = nt.nodes.new("ShaderNodeNormalMap")
        nrm_m.location = (-120, -380)
        nt.links.new(tex_n.outputs["Color"], nrm_m.inputs["Color"])
        nt.links.new(nrm_m.outputs["Normal"], bsdf.inputs["Normal"])

    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat
