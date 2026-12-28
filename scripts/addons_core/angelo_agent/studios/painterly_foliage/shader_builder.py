# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dual EEVEE 5.3 NPR + Cycles Toon Painterly Foliage cutout shader & packed atlas helper (bpy)."""

import bpy
import numpy as np

from ... import color_spaces, material_display_sync
from ...anime_npr_shader_group import NPR_GROUP_NAME, instantiate_npr_group, wire_dual_outputs
from .bark_game_shaders import (  # noqa: F401
    build_cycles_foliage_branch,
    build_game_ready_bark_material,
    build_game_ready_mask_material,
    build_lod3_vertex_color_material,
    build_painterly_bark_material,
    tag_owned_material,
)
from .spec import ATLAS_TILE_MUL


def _by_id(sockets, identifier):
    return next(s for s in sockets if s.identifier == identifier)


def pack_float_rgba_image(name, rgba, *, is_data=True, existing_img=None):
    """Pack a bottom-up float32 ``(H, W, 4)`` NumPy array into a Blender Image (STRAIGHT alpha, packed).

    Always creates a new Image datablock unless an explicitly owned ``existing_img`` of identical
    dimensions is passed (so creating a second tree of the same preset never overwrites the first).
    """
    arr = np.clip(np.asarray(rgba, dtype=np.float32), 0.0, 1.0)
    h, w = int(arr.shape[0]), int(arr.shape[1])
    img = existing_img
    if img is not None and (img.name not in bpy.data.images or img.size[0] != w or img.size[1] != h):
        img = None
    if img is None:
        img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    if is_data:
        color_spaces.mark_stored(img.colorspace_settings)
    else:
        color_spaces.mark_srgb(img.colorspace_settings)
    img.alpha_mode = "STRAIGHT"
    img.pixels.foreach_set(arr.reshape(-1))
    img.pack()
    return img


def read_packed_image_rgba(img):
    """Read a Blender Image's pixels into a bottom-up float32 ``(H, W, 4)`` array, or return None."""
    if img is None or img.size[0] < 1 or img.size[1] < 1:
        return None
    w, h = int(img.size[0]), int(img.size[1])
    flat = np.empty(w * h * 4, dtype=np.float32)
    try:
        img.pixels.foreach_get(flat)
    except Exception:
        return None
    return flat.reshape((h, w, 4))


def _build_effective_normal(tree, *, live_mode="REALIZED", x=-960, y=540):
    """Build world-space smooth canopy normal un-flipped on backfaces (handles INSTANCED pf_nl fallback)."""
    geom = tree.nodes.new("ShaderNodeNewGeometry")
    geom.name = geom.label = "PF_Geom"
    geom.location = (x - 420, y + 60)

    bf_sign = tree.nodes.new("ShaderNodeMath")
    bf_sign.operation = "MULTIPLY_ADD"
    bf_sign.inputs[1].default_value = -2.0
    bf_sign.inputs[2].default_value = 1.0
    bf_sign.location = (x - 220, y - 60)
    tree.links.new(geom.outputs["Backfacing"], bf_sign.inputs[0])

    n_unflip = tree.nodes.new("ShaderNodeVectorMath")
    n_unflip.operation = "SCALE"
    n_unflip.location = (x - 40, y + 40)
    tree.links.new(geom.outputs["Normal"], n_unflip.inputs[0])
    tree.links.new(bf_sign.outputs["Value"], n_unflip.inputs["Scale"])

    if str(live_mode).upper() != "INSTANCED":
        n_norm = tree.nodes.new("ShaderNodeVectorMath")
        n_norm.operation = "NORMALIZE"
        n_norm.location = (x + 160, y + 40)
        tree.links.new(n_unflip.outputs["Vector"], n_norm.inputs[0])
        return n_norm.outputs["Vector"]

    attr_nl = tree.nodes.new("ShaderNodeAttribute")
    attr_nl.attribute_type, attr_nl.attribute_name = "INSTANCER", "pf_nl"
    attr_nl.location = (x - 420, y - 220)

    vt = tree.nodes.new("ShaderNodeVectorTransform")
    vt.vector_type, vt.convert_from, vt.convert_to = "NORMAL", "OBJECT", "WORLD"
    vt.location = (x - 220, y - 220)
    tree.links.new(attr_nl.outputs["Vector"], vt.inputs["Vector"])

    dot2 = tree.nodes.new("ShaderNodeVectorMath")
    dot2.operation = "DOT_PRODUCT"
    dot2.location = (x - 220, y - 380)
    tree.links.new(attr_nl.outputs["Vector"], dot2.inputs[0])
    tree.links.new(attr_nl.outputs["Vector"], dot2.inputs[1])

    has_nl = tree.nodes.new("ShaderNodeMath")
    has_nl.operation = "GREATER_THAN"
    has_nl.inputs[1].default_value = 1e-4
    has_nl.location = (x - 40, y - 360)
    tree.links.new(dot2.outputs["Value"], has_nl.inputs[0])

    mix_n = tree.nodes.new("ShaderNodeMix")
    mix_n.data_type, mix_n.clamp_factor = "VECTOR", True
    mix_n.location = (x + 140, y - 80)
    tree.links.new(has_nl.outputs["Value"], _by_id(mix_n.inputs, "Factor_Float"))
    tree.links.new(n_unflip.outputs["Vector"], _by_id(mix_n.inputs, "A_Vector"))
    tree.links.new(vt.outputs["Vector"], _by_id(mix_n.inputs, "B_Vector"))

    n_norm = tree.nodes.new("ShaderNodeVectorMath")
    n_norm.operation = "NORMALIZE"
    n_norm.location = (x + 320, y - 80)
    tree.links.new(_by_id(mix_n.outputs, "Result_Vector"), n_norm.inputs[0])
    return n_norm.outputs["Vector"]


def _build_tiled_atlas_uv(tree, pf_card_color, *, uv_map="UVMap", x=-1360, y=140):
    """Map card [0, 1] UV into one of the 4 quadrants of the 2x2 brush atlas using ``pf_card.R``."""
    uv_node = tree.nodes.new("ShaderNodeUVMap")
    uv_node.uv_map = str(uv_map or "UVMap")
    uv_node.location = (x - 220, y + 60)

    sep_uv = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(uv_node.outputs["UV"], sep_uv.inputs["Vector"])

    sep_card = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(pf_card_color, sep_card.inputs["Color"])

    r_cl = tree.nodes.new("ShaderNodeMath")
    r_cl.operation = "MULTIPLY"
    r_cl.inputs[1].default_value = float(ATLAS_TILE_MUL)
    tree.links.new(sep_card.outputs["Red"], r_cl.inputs[0])

    idx_f = tree.nodes.new("ShaderNodeMath")
    idx_f.operation = "FLOOR"
    tree.links.new(r_cl.outputs["Value"], idx_f.inputs[0])

    col_i = tree.nodes.new("ShaderNodeMath")
    col_i.operation = "MODULO"
    col_i.inputs[1].default_value = 2.0
    tree.links.new(idx_f.outputs["Value"], col_i.inputs[0])

    div2 = tree.nodes.new("ShaderNodeMath")
    div2.operation = "MULTIPLY"
    div2.inputs[1].default_value = 0.5
    tree.links.new(idx_f.outputs["Value"], div2.inputs[0])
    row_i = tree.nodes.new("ShaderNodeMath")
    row_i.operation = "FLOOR"
    tree.links.new(div2.outputs["Value"], row_i.inputs[0])

    u_off = tree.nodes.new("ShaderNodeMath")
    u_off.operation = "MULTIPLY"
    u_off.inputs[1].default_value = 0.5
    tree.links.new(col_i.outputs["Value"], u_off.inputs[0])
    u_out = tree.nodes.new("ShaderNodeMath")
    u_out.operation = "MULTIPLY_ADD"
    u_out.inputs[1].default_value = 0.5
    tree.links.new(sep_uv.outputs["X"], u_out.inputs[0])
    tree.links.new(u_off.outputs["Value"], u_out.inputs[2])

    v_off = tree.nodes.new("ShaderNodeMath")
    v_off.operation = "MULTIPLY"
    v_off.inputs[1].default_value = 0.5
    tree.links.new(row_i.outputs["Value"], v_off.inputs[0])
    v_out = tree.nodes.new("ShaderNodeMath")
    v_out.operation = "MULTIPLY_ADD"
    v_out.inputs[1].default_value = 0.5
    tree.links.new(sep_uv.outputs["Y"], v_out.inputs[0])
    tree.links.new(v_off.outputs["Value"], v_out.inputs[2])

    comb_uv = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(u_out.outputs["Value"], comb_uv.inputs["X"])
    tree.links.new(v_out.outputs["Value"], comb_uv.inputs["Y"])
    return comb_uv.outputs["Vector"], sep_card


def _apply_card_hsv_jitter(tree, rgba_tuple, hue_sock, val_sock, *, x=0, y=0):
    hsv = tree.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Color"].default_value = tuple(rgba_tuple)
    hsv.inputs["Saturation"].default_value = 1.0
    hsv.location = (x, y)
    if hue_sock is not None:
        tree.links.new(hue_sock, hsv.inputs["Hue"])
    if val_sock is not None:
        tree.links.new(val_sock, hsv.inputs["Value"])
    return hsv.outputs["Color"]


def build_painterly_foliage_material(
    name,
    atlas_image,
    ramp,
    *,
    live_mode="REALIZED",
    shadow_source="PROXY",
    hue_jitter=0.04,
    value_jitter=0.09,
    rim_strength=0.38,
    shadow_density=0.65,
    use_tiled_uv=True,
    uv_map="UVMap",
    existing_mat=None,
):
    """Build or update a dual EEVEE 5.3 NPR + Cycles Toon Painterly Foliage cutout material."""
    mat = existing_mat if existing_mat is not None else bpy.data.materials.new(name=name)
    tag_owned_material(mat, "leaf")
    mat.use_nodes = True
    mat.use_backface_culling = False
    if hasattr(mat, "use_backface_culling_shadow"):
        mat.use_backface_culling_shadow = False
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"

    mid = ramp["mid"]
    mat.diffuse_color = (float(mid[0]), float(mid[1]), float(mid[2]), 1.0)

    tree = mat.node_tree
    tree.nodes.clear()

    attr_card = tree.nodes.new("ShaderNodeAttribute")
    attr_card.attribute_type = "INSTANCER" if str(live_mode).upper() == "INSTANCED" else "GEOMETRY"
    attr_card.attribute_name = "pf_card"

    if use_tiled_uv:
        atlas_uv, sep_card = _build_tiled_atlas_uv(tree, attr_card.outputs["Color"], uv_map=uv_map)
    else:
        uv_node = tree.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = str(uv_map or "UVMap")
        atlas_uv = uv_node.outputs["UV"]
        sep_card = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(attr_card.outputs["Color"], sep_card.inputs["Color"])

    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.name = tex.label = "PF_BrushAtlas"
    tex.image = atlas_image
    tex.extension = "CLIP"
    tree.links.new(atlas_uv, tex.inputs["Vector"])

    sep_tex = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(tex.outputs["Color"], sep_tex.inputs["Color"])

    cam_data = tree.nodes.new("ShaderNodeCameraData")
    dist_mr = tree.nodes.new("ShaderNodeMapRange")
    dist_mr.clamp, dist_mr.interpolation_type = True, "SMOOTHSTEP"
    dist_mr.inputs["From Min"].default_value = 10.0
    dist_mr.inputs["From Max"].default_value = 60.0
    dist_mr.inputs["To Min"].default_value = 0.50
    dist_mr.inputs["To Max"].default_value = 0.35
    tree.links.new(cam_data.outputs["View Z Depth"], dist_mr.inputs["Value"])

    alpha_clip = tree.nodes.new("ShaderNodeMath")
    alpha_clip.name = alpha_clip.label = "PF_AlphaClip"
    alpha_clip.operation = "GREATER_THAN"
    tree.links.new(tex.outputs["Alpha"], alpha_clip.inputs[0])
    tree.links.new(dist_mr.outputs["Result"], alpha_clip.inputs[1])

    lp = tree.nodes.new("ShaderNodeLightPath")
    sh_src = str(shadow_source or "PROXY").upper()
    if sh_src in ("CARDS", "BOTH"):
        eevee_sh_clip = tree.nodes.new("ShaderNodeMath")
        eevee_sh_clip.operation = "GREATER_THAN"
        eevee_sh_clip.inputs[1].default_value = 0.35
        tree.links.new(tex.outputs["Alpha"], eevee_sh_clip.inputs[0])

        eevee_alpha_mix = tree.nodes.new("ShaderNodeMix")
        eevee_alpha_mix.data_type, eevee_alpha_mix.clamp_factor = "FLOAT", True
        tree.links.new(lp.outputs["Is Shadow Ray"], _by_id(eevee_alpha_mix.inputs, "Factor_Float"))
        tree.links.new(alpha_clip.outputs["Value"], _by_id(eevee_alpha_mix.inputs, "A_Float"))
        tree.links.new(eevee_sh_clip.outputs["Value"], _by_id(eevee_alpha_mix.inputs, "B_Float"))
        eevee_alpha = _by_id(eevee_alpha_mix.outputs, "Result_Float")

        cyc_sh_alpha = tree.nodes.new("ShaderNodeMath")
        cyc_sh_alpha.operation = "MULTIPLY"
        cyc_sh_alpha.inputs[1].default_value = max(0.05, min(1.0, float(shadow_density)))
        tree.links.new(alpha_clip.outputs["Value"], cyc_sh_alpha.inputs[0])

        cyc_alpha_mix = tree.nodes.new("ShaderNodeMix")
        cyc_alpha_mix.data_type, cyc_alpha_mix.clamp_factor = "FLOAT", True
        tree.links.new(lp.outputs["Is Shadow Ray"], _by_id(cyc_alpha_mix.inputs, "Factor_Float"))
        tree.links.new(alpha_clip.outputs["Value"], _by_id(cyc_alpha_mix.inputs, "A_Float"))
        tree.links.new(cyc_sh_alpha.outputs["Value"], _by_id(cyc_alpha_mix.inputs, "B_Float"))
        cycles_alpha = _by_id(cyc_alpha_mix.outputs, "Result_Float")
    else:
        eevee_alpha = alpha_clip.outputs["Value"]
        cycles_alpha = alpha_clip.outputs["Value"]

    hj = max(0.0, min(0.25, float(hue_jitter)))
    vj = max(0.0, min(0.40, float(value_jitter)))

    g_cent = tree.nodes.new("ShaderNodeMath")
    g_cent.operation = "SUBTRACT"
    g_cent.inputs[1].default_value = 0.5
    tree.links.new(sep_card.outputs["Green"], g_cent.inputs[0])
    hue_sock = tree.nodes.new("ShaderNodeMath")
    hue_sock.operation = "MULTIPLY_ADD"
    hue_sock.inputs[1].default_value = hj
    hue_sock.inputs[2].default_value = 0.5
    tree.links.new(g_cent.outputs["Value"], hue_sock.inputs[0])

    b_cent = tree.nodes.new("ShaderNodeMath")
    b_cent.operation = "SUBTRACT"
    b_cent.inputs[1].default_value = 0.5
    tree.links.new(sep_card.outputs["Blue"], b_cent.inputs[0])
    r_cent = tree.nodes.new("ShaderNodeMath")
    r_cent.operation = "SUBTRACT"
    r_cent.inputs[1].default_value = 0.5
    tree.links.new(sep_tex.outputs["Red"], r_cent.inputs[0])

    val_card = tree.nodes.new("ShaderNodeMath")
    val_card.operation = "MULTIPLY_ADD"
    val_card.inputs[1].default_value = 2.0 * vj
    val_card.inputs[2].default_value = 1.0
    tree.links.new(b_cent.outputs["Value"], val_card.inputs[0])

    val_sock = tree.nodes.new("ShaderNodeMath")
    val_sock.operation = "MULTIPLY_ADD"
    val_sock.inputs[1].default_value = 0.28
    tree.links.new(r_cent.outputs["Value"], val_sock.inputs[0])
    tree.links.new(val_card.outputs["Value"], val_sock.inputs[2])

    ao_guard = tree.nodes.new("ShaderNodeMath")
    ao_guard.operation = "GREATER_THAN"
    ao_guard.inputs[1].default_value = 0.01
    tree.links.new(attr_card.outputs["Alpha"], ao_guard.inputs[0])
    ao_raw = tree.nodes.new("ShaderNodeMix")
    ao_raw.data_type = "FLOAT"
    tree.links.new(ao_guard.outputs["Value"], _by_id(ao_raw.inputs, "Factor_Float"))
    _by_id(ao_raw.inputs, "A_Float").default_value = 1.0
    tree.links.new(attr_card.outputs["Alpha"], _by_id(ao_raw.inputs, "B_Float"))
    ao_sock = tree.nodes.new("ShaderNodeMath")
    ao_sock.operation = "MULTIPLY_ADD"
    ao_sock.inputs[1].default_value = 0.24
    ao_sock.inputs[2].default_value = 0.76
    ao_sock.use_clamp = True
    tree.links.new(_by_id(ao_raw.outputs, "Result_Float"), ao_sock.inputs[0])

    lit_col = _apply_card_hsv_jitter(tree, ramp["lit"], hue_sock.outputs["Value"], val_sock.outputs["Value"], x=60, y=320)
    mid_col = _apply_card_hsv_jitter(tree, ramp["mid"], hue_sock.outputs["Value"], val_sock.outputs["Value"], x=60, y=120)
    sh_col = _apply_card_hsv_jitter(tree, ramp["shadow"], None, val_card.outputs["Value"], x=60, y=-80)

    n_eff = _build_effective_normal(tree, live_mode=live_mode, x=-620, y=620)

    edge_rim = tree.nodes.new("ShaderNodeMath")
    edge_rim.operation = "MULTIPLY_ADD"
    edge_rim.inputs[1].default_value = 0.50
    edge_rim.inputs[2].default_value = 0.65
    tree.links.new(sep_tex.outputs["Green"], edge_rim.inputs[0])
    rim_dyn = tree.nodes.new("ShaderNodeMath")
    rim_dyn.operation = "MULTIPLY"
    rim_dyn.inputs[1].default_value = float(rim_strength)
    tree.links.new(edge_rim.outputs["Value"], rim_dyn.inputs[0])

    is_cloud = bool(ramp.get("cloud_mode", False))
    shadow_floor = 0.84 if is_cloud else 0.78
    npr_vals = {
        "Shadow Floor": shadow_floor,
        "Shadow Threshold": 0.50 if is_cloud else 0.54,
        "Shadow Softness": 0.14 if is_cloud else 0.08,
        "Midtone Threshold": 0.70 if is_cloud else 0.72,
        "Midtone Strength": 0.36, "Terminator Width": 0.11, "Terminator Strength": 0.44,
        "Cast Shadow Softness": 0.08, "Cast Shadow Threshold": 0.45, "Cast Shadow Crispness": 0.72,
        "Specular Color": ramp["rim"], "Specular Strength": 0.0, "Specular Roughness": 0.65,
        "Rim Color": ramp["rim"], "Rim Threshold": 0.58, "Rim Softness": 0.14, "Rim Light Gating": 0.80,
    }
    npr_node = instantiate_npr_group(
        tree, None, values=npr_vals,
        links={
            "Base Color": lit_col, "Shadow Color": sh_col, "Terminator Color": mid_col,
            "AO Factor": ao_sock.outputs["Value"], "Rim Strength": rim_dyn.outputs["Value"], "Normal": n_eff,
        },
        location=(440, 260), name=NPR_GROUP_NAME,
    )

    transp_e = tree.nodes.new("ShaderNodeBsdfTransparent")
    mix_e = tree.nodes.new("ShaderNodeMixShader")
    mix_e.name = mix_e.label = "PF_AlphaCutout_EEVEE"
    tree.links.new(eevee_alpha, mix_e.inputs["Fac"])
    tree.links.new(transp_e.outputs["BSDF"], mix_e.inputs[1])
    tree.links.new(npr_node.outputs["Shader"], mix_e.inputs[2])

    cyc_surf = build_cycles_foliage_branch(
        tree, n_eff, lit_col, mid_col, sh_col, ramp["rim"],
        ao_sock=ao_sock.outputs["Value"], edge_sock=sep_tex.outputs["Green"],
        rim_strength=rim_strength, shadow_floor=shadow_floor, x=180, y=-540,
    )
    transp_c = tree.nodes.new("ShaderNodeBsdfTransparent")
    mix_c = tree.nodes.new("ShaderNodeMixShader")
    mix_c.name = mix_c.label = "PF_AlphaCutout_Cycles"
    tree.links.new(cycles_alpha, mix_c.inputs["Fac"])
    tree.links.new(transp_c.outputs["BSDF"], mix_c.inputs[1])
    tree.links.new(cyc_surf, mix_c.inputs[2])

    wire_dual_outputs(tree, mix_e.outputs["Shader"], mix_c.outputs["Shader"], x=1620, y=-80)
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat
