# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Principled BSDF / Displacement / POM / glTF AO shader graph & live preview for Image to PBR."""

import bpy

from . import material_display_sync as display
from .image_to_pbr_spec import PREVIEW_CHANNELS
from .refusal_codes import RefusalError
from .v300_path_guard import safe_filename

SLOT_PROP = "angelo_i2pbr_slot"
POM_OWNED_PROP = "angelo_i2pbr_pom"
PREVIEW_PROP = "angelo_i2pbr_preview"


def _socket_by_id(sockets, identifier, fallback_idx=0):
    """Look up a Blender 5.3 ShaderNodeMix socket cleanly by ``.identifier``."""
    for sock in sockets:
        if getattr(sock, "identifier", "") == identifier:
            return sock
    return sockets[fallback_idx]


def _attach_gltf_occlusion(nt, n_ao, *, stage=None):
    """Wire AO into a standard ``glTF Material Output`` group so glTF/GLB & engine_export carry occlusionTexture."""
    try:
        from .web_export import _addon
        _addon()
        from io_scene_gltf2.blender.com.material_helpers import create_settings_group, get_gltf_node_name
        gname = get_gltf_node_name()
        is_staged = stage is not None and hasattr(stage, "track_id")
        owned = getattr(stage, "owned_ids", ()) if is_staged else ()
        grp = next(
            (t for t in bpy.data.node_groups if t.bl_idname == "ShaderNodeTree"
             and t.name.lower().startswith(gname.lower()) and "Occlusion" in t.interface.items_tree
             and (not is_staged or t in owned)),
            None,
        )
        if grp is None:
            grp = create_settings_group(gname)
            if is_staged:
                stage.track_id(grp)
        gnode = nt.nodes.new("ShaderNodeGroup")
        gnode.name, gnode.label, gnode.node_tree = "I2PBR_glTF_Output", "glTF Material Output", grp
        gnode.location = (520, -140)
        nt.links.new(n_ao.outputs["Color"], gnode.inputs["Occlusion"])
    except Exception:  # noqa: BLE001
        pass


def build_pbr_shader_tree(mat, imgs, cfg, *, uv_map="", stage=None):
    """Wire audit-hardened Principled BSDF, UVMap, masked Coat, Displacement/POM & glTF AO output."""
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.name, out.label, out.location = "I2PBR_Output", "Material Output", (560, 140)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name, bsdf.label, bsdf.location = "I2PBR_BSDF", "Principled BSDF", (200, 140)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = float(cfg["ior"])
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = float(cfg["coat_roughness"])

    if uv_map:
        tc = nt.nodes.new("ShaderNodeUVMap")
        tc.name, tc.uv_map, tc.location = "I2PBR_UVMap", uv_map, (-960, 40)
        uv_out = tc.outputs["UV"]
    else:
        tc = nt.nodes.new("ShaderNodeTexCoord")
        tc.name, tc.location = "I2PBR_TexCoord", (-960, 40)
        uv_out = tc.outputs["UV"]
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.name, mp.location = "I2PBR_Mapping", (-740, 40)
    mp.inputs["Scale"].default_value = (float(cfg["uv_scale"][0]), float(cfg["uv_scale"][1]), 1.0)
    nt.links.new(uv_out, mp.inputs["Vector"])

    def _tex_node(slot_key, label, img, y_loc, *, link_uv=True):
        node = nt.nodes.new("ShaderNodeTexImage")
        node.name, node.label, node.image = f"I2PBR_{slot_key}", label, img
        node.location = (-440, y_loc)
        node[SLOT_PROP] = slot_key
        if link_uv:
            nt.links.new(mp.outputs["Vector"], node.inputs["Vector"])
        return node

    n_base = _tex_node("BASE_COLOR", "Base Color (Delighted)", imgs["BASE_COLOR"], 360)
    n_ao = _tex_node("AO", "Ambient Occlusion", imgs["AO"], 100)
    n_rough = _tex_node("ROUGHNESS", "Roughness", imgs["ROUGHNESS"], -160)
    n_norm = _tex_node("NORMAL", "Normal", imgs["NORMAL"], -420)
    disp_mode = str(cfg.get("displacement_mode") or "DISPLACEMENT").upper()
    n_height = _tex_node("HEIGHT", "Height / Displacement", imgs["HEIGHT"], -680, link_uv=(disp_mode == "DISPLACEMENT"))
    n_metal = _tex_node("METALLIC", "Metallic", imgs["METALLIC"], -940) if imgs.get("METALLIC") is not None else None

    color_out = n_base.outputs["Color"]
    ao_mix_fac = float(cfg.get("ao_in_albedo", 0.0))
    if ao_mix_fac > 1e-4:
        ao_mix = nt.nodes.new("ShaderNodeMix")
        ao_mix.name, ao_mix.label = "I2PBR_AO_Multiply", "AO Multiply"
        ao_mix.data_type, ao_mix.blend_type = "RGBA", "MULTIPLY"
        ao_mix.clamp_factor, ao_mix.clamp_result = True, True
        ao_mix.location = (-120, 260)
        _socket_by_id(ao_mix.inputs, "Factor_Float", 0).default_value = ao_mix_fac
        nt.links.new(color_out, _socket_by_id(ao_mix.inputs, "A_Color", 6))
        nt.links.new(n_ao.outputs["Color"], _socket_by_id(ao_mix.inputs, "B_Color", 7))
        color_out = _socket_by_id(ao_mix.outputs, "Result_Color", 2)

    if "Alpha" in bsdf.inputs and imgs.get("_has_alpha"):
        nt.links.new(n_base.outputs["Alpha"], bsdf.inputs["Alpha"])
    nt.links.new(n_rough.outputs["Color"], bsdf.inputs["Roughness"])
    if n_metal is not None:
        nt.links.new(n_metal.outputs["Color"], bsdf.inputs["Metallic"])

    # Physically mask Clearcoat by smoothness so porous matte grout never gets wet mirror glaze!
    coat_w = float(cfg.get("coat_weight", 0.0))
    if "Coat Weight" in bsdf.inputs:
        if coat_w > 1e-4:
            mr = nt.nodes.new("ShaderNodeMapRange")
            mr.name, mr.label, mr.clamp = "I2PBR_CoatMask", "Coat Smoothness Mask", True
            mr.location = (-100, -140)
            mr.inputs["From Min"].default_value = 0.42
            mr.inputs["From Max"].default_value = 0.72
            mr.inputs["To Min"].default_value = coat_w
            mr.inputs["To Max"].default_value = 0.0
            nt.links.new(n_rough.outputs["Color"], mr.inputs["Value"])
            nt.links.new(mr.outputs["Result"], bsdf.inputs["Coat Weight"])
        else:
            bsdf.inputs["Coat Weight"].default_value = 0.0

    # Normal strength is baked into texture pixels -> Strength=1.0 prevents quadratic s^2!
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.name, nm.label, nm.location = "I2PBR_NormalMap", "Normal Map", (-120, -380)
    nm.inputs["Strength"].default_value = 1.0
    if uv_map:
        nm.uv_map = uv_map
    if hasattr(nm, "convention"):
        nm.convention = str(cfg.get("normal_format") or "OPENGL").upper()
    if disp_mode == "DISPLACEMENT" and hasattr(nm, "base"):
        nm.base = "ORIGINAL"
    nt.links.new(n_norm.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    pom_grp = None
    if disp_mode == "DISPLACEMENT":
        dp = nt.nodes.new("ShaderNodeDisplacement")
        dp.name, dp.label, dp.location = "I2PBR_Displacement", "Displacement", (200, -440)
        dp.inputs["Midlevel"].default_value = 0.5
        dp.inputs["Scale"].default_value = float(cfg["displacement_scale"])
        nt.links.new(n_height.outputs["Color"], dp.inputs["Height"])
        nt.links.new(dp.outputs["Displacement"], out.inputs["Displacement"])
        if hasattr(mat, "displacement_method"):
            mat.displacement_method = "DISPLACEMENT"
    elif disp_mode == "POM":
        from .openpbr_pom import _build_pom_node_group, record_pom_vector_link
        uniq = f"Angelo_POM_I2PBR_{safe_filename(mat.name, max_len=24)}_{mat.as_pointer() & 0xFFFF:04x}"
        pom_grp = _build_pom_node_group(uniq, imgs["HEIGHT"], steps=12, self_shadow=True, uv_map=uv_map, context=stage)
        pom_grp[POM_OWNED_PROP] = True
        pom = nt.nodes.new("ShaderNodeGroup")
        pom.name, pom.label, pom.node_tree = "Angelo_POM", "Angelo POM", pom_grp
        pom.location = (-580, -140)
        pom.inputs["Depth Scale"].default_value = max(0.004, min(0.15, float(cfg["displacement_scale"])))
        pom.inputs["Shadow Softness"].default_value = 0.35
        nt.links.new(mp.outputs["Vector"], pom.inputs["UV"])
        for tnode in [n_base, n_ao, n_rough, n_norm] + ([n_metal] if n_metal is not None else []):
            record_pom_vector_link(nt, pom, tnode)
            for lk in list(tnode.inputs["Vector"].links):
                nt.links.remove(lk)
            nt.links.new(pom.outputs["Displaced UV"], tnode.inputs["Vector"])
        if "Self Shadow" in pom.outputs:
            sh_mix = nt.nodes.new("ShaderNodeMix")
            sh_mix.name, sh_mix.label = "I2PBR_POM_Shadow", "POM Self Shadow"
            sh_mix.data_type, sh_mix.blend_type = "RGBA", "MULTIPLY"
            sh_mix.clamp_factor, sh_mix.clamp_result = True, True
            sh_mix.location = (20, 260)
            _socket_by_id(sh_mix.inputs, "Factor_Float", 0).default_value = 0.55
            nt.links.new(color_out, _socket_by_id(sh_mix.inputs, "A_Color", 6))
            nt.links.new(pom.outputs["Self Shadow"], _socket_by_id(sh_mix.inputs, "B_Color", 7))
            color_out = _socket_by_id(sh_mix.outputs, "Result_Color", 2)
        if hasattr(mat, "displacement_method"):
            mat.displacement_method = "BUMP"
    elif hasattr(mat, "displacement_method"):
        mat.displacement_method = "BUMP"

    nt.links.new(color_out, bsdf.inputs["Base Color"])
    _attach_gltf_occlusion(nt, n_ao, stage=stage)

    if imgs.get("SOURCE") is not None:
        src_n = nt.nodes.new("ShaderNodeTexImage")
        src_n.name, src_n.label, src_n.image = "I2PBR_SOURCE", "Source Photo (Reference)", imgs["SOURCE"]
        src_n.location, src_n.mute = (-740, -420), True
        src_n[SLOT_PROP] = "SOURCE"

    mat[PREVIEW_PROP] = "FINAL"
    try:
        display.sync(mat, display.CREATED, images=display.LOAD)
    except Exception:  # noqa: BLE001
        pass
    return pom_grp


def get_preview_channel(mat):
    """Return the active viewport preview channel on ``mat`` (``FINAL`` or a map key)."""
    if mat is None:
        return "FINAL"
    val = str(mat.get(PREVIEW_PROP) or "FINAL").upper()
    return val if val in PREVIEW_CHANNELS else "FINAL"


def set_preview_channel(mat, channel):
    """Non-destructively switch ``mat``'s Material Output between final PBR BSDF and an individual map."""
    if mat is None or mat.node_tree is None:
        raise RefusalError("No active Image to PBR material to preview", code="VALIDATION")
    ch = str(channel or "FINAL").upper()
    if ch not in PREVIEW_CHANNELS:
        raise RefusalError(f"Unsupported preview channel: {channel}", code="VALIDATION")
    nt = mat.node_tree
    out = nt.nodes.get("I2PBR_Output") or next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    bsdf = nt.nodes.get("I2PBR_BSDF") or next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if out is None or bsdf is None:
        raise RefusalError("Material node tree is missing Output or Principled BSDF", code="VALIDATION")

    for lk in list(out.inputs["Surface"].links):
        nt.links.remove(lk)
    prev_node = nt.nodes.get("I2PBR_Preview")

    if ch == "FINAL":
        if prev_node is not None:
            nt.nodes.remove(prev_node)
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        mat[PREVIEW_PROP] = "FINAL"
        return "FINAL"

    src_node = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and n.get(SLOT_PROP) == ch), None)
    if src_node is None or src_node.image is None:
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        mat[PREVIEW_PROP] = "FINAL"
        return "FINAL"

    if prev_node is None:
        prev_node = nt.nodes.new("ShaderNodeEmission")
        prev_node.name, prev_node.label = "I2PBR_Preview", "Map Channel Preview"
        prev_node.location = (360, 340)
    prev_node.inputs["Strength"].default_value = 1.0
    for lk in list(prev_node.inputs["Color"].links):
        nt.links.remove(lk)
    nt.links.new(src_node.outputs["Color"], prev_node.inputs["Color"])
    nt.links.new(prev_node.outputs["Emission"], out.inputs["Surface"])
    mat[PREVIEW_PROP] = ch
    return ch


def update_live_shader_params(mat, params):
    """Instant <1 ms live shader-node tuning (UV tiling, displacement/POM depth, normal strength ratio)."""
    if mat is None or mat.node_tree is None:
        return False
    nt = mat.node_tree
    changed = False
    if "uv_scale" in params:
        mp = nt.nodes.get("I2PBR_Mapping")
        if mp is not None and "Scale" in mp.inputs:
            sc = params["uv_scale"]
            mp.inputs["Scale"].default_value = (float(sc[0]), float(sc[1]), 1.0)
            changed = True
    if "displacement_scale" in params and params["displacement_scale"] is not None:
        val = float(params["displacement_scale"])
        dp = nt.nodes.get("I2PBR_Displacement")
        if dp is not None and "Scale" in dp.inputs:
            dp.inputs["Scale"].default_value = val
            changed = True
        pom = nt.nodes.get("Angelo_POM")
        if pom is not None and "Depth Scale" in pom.inputs:
            pom.inputs["Depth Scale"].default_value = max(0.004, min(0.15, val))
            changed = True
    if "normal_strength_ratio" in params and params["normal_strength_ratio"] is not None:
        nm = nt.nodes.get("I2PBR_NormalMap")
        if nm is not None and "Strength" in nm.inputs:
            nm.inputs["Strength"].default_value = max(0.0, min(3.0, float(params["normal_strength_ratio"])))
            changed = True
    return changed
