# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cycles foliage branch, stylized bark, Principled game bark/MASK & LOD3 shaders (bpy)."""

import bpy

from ... import material_display_sync
from ...anime_npr_shader_group import NPR_GROUP_NAME, instantiate_npr_group, wire_dual_outputs
from .spec import OWNED_MAT_KEY


def _by_id(sockets, identifier):
    return next(s for s in sockets if s.identifier == identifier)


def tag_owned_material(mat, role="owned"):
    mat[OWNED_MAT_KEY] = str(role)
    return mat


def get_owned_material(name, role=None):
    """Reuse an existing material ONLY when it carries Angelo's ownership tag (never clobber user materials)."""
    mat = bpy.data.materials.get(name)
    if mat is None:
        return None
    tag = mat.get(OWNED_MAT_KEY)
    if not tag:
        return None
    if role is not None and tag != role:
        return None
    return mat


def build_cycles_foliage_branch(
    tree,
    n_eff,
    lit_col,
    mid_col,
    sh_col,
    rim_col,
    *,
    ao_sock,
    edge_sock,
    rim_strength,
    shadow_floor=0.76,
    x=120,
    y=-460,
):
    """Build Cycles Toon + ShadowFill + Midtone + Directional Rim branch matching EEVEE NPR closely."""
    ao_gray = tree.nodes.new("ShaderNodeCombineColor")
    ao_gray.location = (x - 420, y - 240)
    for ch in ("Red", "Green", "Blue"):
        tree.links.new(ao_sock, ao_gray.inputs[ch])

    lit_ao = tree.nodes.new("ShaderNodeMix")
    lit_ao.data_type, lit_ao.blend_type, lit_ao.clamp_result = "RGBA", "MULTIPLY", True
    _by_id(lit_ao.inputs, "Factor_Float").default_value = 1.0
    lit_ao.location = (x - 240, y + 60)
    tree.links.new(lit_col, _by_id(lit_ao.inputs, "A_Color"))
    tree.links.new(ao_gray.outputs["Color"], _by_id(lit_ao.inputs, "B_Color"))

    sh_ao = tree.nodes.new("ShaderNodeMix")
    sh_ao.data_type, sh_ao.blend_type, sh_ao.clamp_result = "RGBA", "MULTIPLY", True
    _by_id(sh_ao.inputs, "Factor_Float").default_value = 1.0
    sh_ao.location = (x - 240, y - 160)
    tree.links.new(sh_col, _by_id(sh_ao.inputs, "A_Color"))
    tree.links.new(ao_gray.outputs["Color"], _by_id(sh_ao.inputs, "B_Color"))

    sh_scaled = tree.nodes.new("ShaderNodeMix")
    sh_scaled.data_type, sh_scaled.blend_type, sh_scaled.clamp_result = "RGBA", "MULTIPLY", True
    _by_id(sh_scaled.inputs, "Factor_Float").default_value = 1.0
    _by_id(sh_scaled.inputs, "B_Color").default_value = (shadow_floor, shadow_floor, shadow_floor, 1.0)
    sh_scaled.location = (x - 60, y - 160)
    tree.links.new(_by_id(sh_ao.outputs, "Result_Color"), _by_id(sh_scaled.inputs, "A_Color"))

    delta = tree.nodes.new("ShaderNodeMix")
    delta.data_type, delta.blend_type, delta.clamp_result = "RGBA", "SUBTRACT", True
    _by_id(delta.inputs, "Factor_Float").default_value = 1.0
    delta.location = (x + 120, y + 60)
    tree.links.new(_by_id(lit_ao.outputs, "Result_Color"), _by_id(delta.inputs, "A_Color"))
    tree.links.new(_by_id(sh_scaled.outputs, "Result_Color"), _by_id(delta.inputs, "B_Color"))

    diff_mix = tree.nodes.new("ShaderNodeMix")
    diff_mix.data_type, diff_mix.blend_type = "RGBA", "MIX"
    _by_id(diff_mix.inputs, "Factor_Float").default_value = 0.22
    diff_mix.location = (x + 300, y + 60)
    tree.links.new(_by_id(delta.outputs, "Result_Color"), _by_id(diff_mix.inputs, "A_Color"))
    tree.links.new(mid_col, _by_id(diff_mix.inputs, "B_Color"))

    toon = tree.nodes.new("ShaderNodeBsdfToon")
    toon.component = "DIFFUSE"
    toon.inputs["Size"].default_value = 0.56
    toon.inputs["Smooth"].default_value = 0.14
    toon.location = (x + 480, y + 80)
    tree.links.new(_by_id(diff_mix.outputs, "Result_Color"), toon.inputs["Color"])
    tree.links.new(n_eff, toon.inputs["Normal"])

    sh_fill = tree.nodes.new("ShaderNodeEmission")
    sh_fill.inputs["Strength"].default_value = float(shadow_floor)
    sh_fill.location = (x + 480, y - 120)
    tree.links.new(_by_id(sh_ao.outputs, "Result_Color"), sh_fill.inputs["Color"])

    add_base = tree.nodes.new("ShaderNodeAddShader")
    add_base.location = (x + 680, y)
    tree.links.new(toon.outputs["BSDF"], add_base.inputs[0])
    tree.links.new(sh_fill.outputs["Emission"], add_base.inputs[1])
    cur = add_base.outputs["Shader"]

    if float(rim_strength) > 1e-4:
        lw = tree.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.45
        lw.location = (x + 120, y - 340)
        tree.links.new(n_eff, lw.inputs["Normal"])

        rim_mr = tree.nodes.new("ShaderNodeMapRange")
        rim_mr.clamp, rim_mr.interpolation_type = True, "SMOOTHSTEP"
        rim_mr.inputs["From Min"].default_value = 0.56
        rim_mr.inputs["From Max"].default_value = 0.88
        rim_mr.location = (x + 300, y - 340)
        tree.links.new(lw.outputs["Facing"], rim_mr.inputs["Value"])

        edge_boost = tree.nodes.new("ShaderNodeMath")
        edge_boost.operation = "MULTIPLY_ADD"
        edge_boost.inputs[1].default_value = 0.55
        edge_boost.inputs[2].default_value = 0.55
        edge_boost.location = (x + 300, y - 520)
        tree.links.new(edge_sock, edge_boost.inputs[0])

        rim_w = tree.nodes.new("ShaderNodeMath")
        rim_w.operation = "MULTIPLY"
        rim_w.location = (x + 480, y - 360)
        tree.links.new(rim_mr.outputs["Result"], rim_w.inputs[0])
        tree.links.new(edge_boost.outputs["Value"], rim_w.inputs[1])

        rim_str = tree.nodes.new("ShaderNodeMath")
        rim_str.operation = "MULTIPLY"
        rim_str.inputs[1].default_value = float(rim_strength) * 0.65
        rim_str.location = (x + 640, y - 360)
        tree.links.new(rim_w.outputs["Value"], rim_str.inputs[0])

        rim_emit = tree.nodes.new("ShaderNodeEmission")
        rim_emit.inputs["Color"].default_value = tuple(rim_col)
        rim_emit.location = (x + 800, y - 280)
        tree.links.new(rim_str.outputs["Value"], rim_emit.inputs["Strength"])

        add_rim = tree.nodes.new("ShaderNodeAddShader")
        add_rim.location = (x + 960, y - 60)
        tree.links.new(cur, add_rim.inputs[0])
        tree.links.new(rim_emit.outputs["Emission"], add_rim.inputs[1])
        cur = add_rim.outputs["Shader"]

    return cur


def build_painterly_bark_material(name, ramp, *, existing_mat=None):
    """Build a stylized anime bark material: Z-banded wave + stretched noise + canopy ``pf_ao`` darkening."""
    mat = existing_mat if existing_mat is not None else bpy.data.materials.new(name=name)
    tag_owned_material(mat, "bark")
    mat.use_nodes = True
    bark_lit, bark_sh = ramp["bark"], ramp["bark_shadow"]
    mat.diffuse_color = (float(bark_lit[0]), float(bark_lit[1]), float(bark_lit[2]), 1.0)

    tree = mat.node_tree
    tree.nodes.clear()
    tex_coord = tree.nodes.new("ShaderNodeTexCoord")
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (6.0, 6.0, 0.7)
    tree.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])

    wave = tree.nodes.new("ShaderNodeTexWave")
    wave.wave_type, wave.bands_direction = "BANDS", "Z"
    wave.inputs["Scale"].default_value = 3.2
    wave.inputs["Distortion"].default_value = 4.5
    wave.inputs["Detail"].default_value = 2.0
    tree.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 4.5
    noise.inputs["Detail"].default_value = 3.0
    tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    mix_pat = tree.nodes.new("ShaderNodeMath")
    mix_pat.operation = "MULTIPLY_ADD"
    mix_pat.inputs[1].default_value = 0.55
    tree.links.new(wave.outputs["Fac"], mix_pat.inputs[0])
    n_sc = tree.nodes.new("ShaderNodeMath")
    n_sc.operation = "MULTIPLY"
    n_sc.inputs[1].default_value = 0.45
    tree.links.new(noise.outputs["Fac"], n_sc.inputs[0])
    tree.links.new(n_sc.outputs["Value"], mix_pat.inputs[2])

    ramp_n = tree.nodes.new("ShaderNodeValToRGB")
    ramp_n.color_ramp.interpolation = "LINEAR"
    el0, el1 = ramp_n.color_ramp.elements[0], ramp_n.color_ramp.elements[1]
    el0.position, el0.color = 0.25, (bark_lit[0] * 0.72, bark_lit[1] * 0.72, bark_lit[2] * 0.76, 1.0)
    el1.position, el1.color = 0.78, (min(1.0, bark_lit[0] * 1.18), min(1.0, bark_lit[1] * 1.15), min(1.0, bark_lit[2] * 1.08), 1.0)
    el_m = ramp_n.color_ramp.elements.new(0.52)
    el_m.color = tuple(bark_lit)
    tree.links.new(mix_pat.outputs["Value"], ramp_n.inputs["Fac"])

    ao_attr = tree.nodes.new("ShaderNodeAttribute")
    ao_attr.attribute_name = "pf_ao"
    ao_has = tree.nodes.new("ShaderNodeMath")
    ao_has.operation = "GREATER_THAN"
    ao_has.inputs[1].default_value = 0.01
    tree.links.new(ao_attr.outputs["Fac"], ao_has.inputs[0])
    ao_mix = tree.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "FLOAT"
    tree.links.new(ao_has.outputs["Value"], _by_id(ao_mix.inputs, "Factor_Float"))
    _by_id(ao_mix.inputs, "A_Float").default_value = 1.0
    tree.links.new(ao_attr.outputs["Fac"], _by_id(ao_mix.inputs, "B_Float"))

    npr_vals = {
        "Shadow Color": bark_sh, "Shadow Floor": 0.72, "Shadow Threshold": 0.56, "Shadow Softness": 0.06,
        "Midtone Threshold": 0.74, "Midtone Strength": 0.25,
        "Terminator Color": (bark_lit[0] * 0.85, bark_lit[1] * 0.65, bark_lit[2] * 0.58, 1.0),
        "Terminator Width": 0.07, "Terminator Strength": 0.30, "Specular Strength": 0.04,
        "Rim Strength": 0.08, "Rim Color": ramp["lit"],
    }
    npr = instantiate_npr_group(
        tree, None, values=npr_vals,
        links={"Base Color": ramp_n.outputs["Color"], "AO Factor": _by_id(ao_mix.outputs, "Result_Float")},
        location=(220, 180), name=NPR_GROUP_NAME,
    )

    toon = tree.nodes.new("ShaderNodeBsdfToon")
    toon.component = "DIFFUSE"
    toon.inputs["Size"].default_value = 0.52
    toon.inputs["Smooth"].default_value = 0.12
    tree.links.new(ramp_n.outputs["Color"], toon.inputs["Color"])
    sh_fill = tree.nodes.new("ShaderNodeEmission")
    sh_fill.inputs["Color"].default_value = tuple(bark_sh)
    sh_fill.inputs["Strength"].default_value = 0.45
    add_c = tree.nodes.new("ShaderNodeAddShader")
    tree.links.new(toon.outputs["BSDF"], add_c.inputs[0])
    tree.links.new(sh_fill.outputs["Emission"], add_c.inputs[1])

    wire_dual_outputs(tree, npr.outputs["Shader"], add_c.outputs["Shader"], x=720, y=0)
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_game_ready_mask_material(name, albedo_atlas_image, *, single_sided=True):
    """Build or reuse tagged glTF 2.0 / FBX Principled MASK material emitting exact alphaMode=MASK."""
    mat = get_owned_material(name, role="game_leaf") or bpy.data.materials.new(name=name)
    tag_owned_material(mat, "game_leaf")
    mat.use_nodes = True
    mat.use_backface_culling = bool(single_sided)
    if hasattr(mat, "use_backface_culling_shadow"):
        mat.use_backface_culling_shadow = bool(single_sided)
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"

    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.85
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.12
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = albedo_atlas_image
    clip = tree.nodes.new("ShaderNodeMath")
    clip.operation = "GREATER_THAN"
    clip.inputs[1].default_value = 0.5
    tree.links.new(tex.outputs["Alpha"], clip.inputs[0])
    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(clip.outputs["Value"], bsdf.inputs["Alpha"])
    tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_game_ready_bark_material(name, ramp):
    """Build or reuse tagged Principled BSDF bark material so GLB/FBX trunk exports keep exact bark color."""
    mat = get_owned_material(name, role="game_bark") or bpy.data.materials.new(name=name)
    tag_owned_material(mat, "game_bark")
    mat.use_nodes = True
    bark = ramp["bark"]
    mat.diffuse_color = (float(bark[0]), float(bark[1]), float(bark[2]), 1.0)
    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (float(bark[0]), float(bark[1]), float(bark[2]), 1.0)
    bsdf.inputs["Roughness"].default_value = 0.88
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.08
    tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_lod3_vertex_color_material(name):
    """Build or reuse tagged opaque vertex-color material reading ``Col`` for proxy LOD3."""
    mat = get_owned_material(name, role="lod3_mat") or bpy.data.materials.new(name=name)
    tag_owned_material(mat, "lod3_mat")
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "Col"
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.88
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.05
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat
