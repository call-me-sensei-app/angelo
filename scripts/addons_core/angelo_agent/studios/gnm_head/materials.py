# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photorealistic procedural PBR shaders & anatomical skin tinting for GNM / CC0 Realistic Heads."""

import bpy
import numpy as np

# Preset skin base tones (calibrated linear RGB for AgX/Filmic EEVEE Material Preview)
PRESET_SKIN_TONES = {
    "NEUTRAL_ADULT": (0.48, 0.26, 0.17),
    "YOUNG_FEMININE": (0.54, 0.31, 0.22),
    "MATURE_MASCULINE": (0.40, 0.21, 0.13),
    "STYLIZED_REALISTIC": (0.50, 0.28, 0.19),
    "ELDER_CHARACTER": (0.46, 0.27, 0.19),
}

SKIN_TINT_ATTR = "Angelo_SkinTint"


def _reset_principled(mat):
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (420, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (120, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return nt, bsdf, out


def _set_input(bsdf, name, value):
    if name in bsdf.inputs:
        bsdf.inputs[name].default_value = value


def ensure_skin_material(name="Angelo_GNM_Skin_UDIM1001", base_color=(0.64, 0.43, 0.34)):
    """Build photorealistic SSS human skin shader reading per-vertex ``Angelo_SkinTint`` + micro-pore bump."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    nt, bsdf, _ = _reset_principled(mat)

    # Read anatomical vertex color tint (skin warmth, rosy lips, subtle cheeks/brows/creases)
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = SKIN_TINT_ATTR
    attr.location = (-420, 140)

    # Subtle macro skin mottling so skin never looks like uniform plastic
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-780, -80)

    n_mottle = nt.nodes.new("ShaderNodeTexNoise")
    n_mottle.location = (-520, 10)
    n_mottle.inputs["Scale"].default_value = 38.0
    n_mottle.inputs["Detail"].default_value = 6.0
    n_mottle.inputs["Roughness"].default_value = 0.62
    nt.links.new(tc.outputs["Object"], n_mottle.inputs["Vector"])

    mottle_ramp = nt.nodes.new("ShaderNodeValToRGB")
    mottle_ramp.location = (-320, 10)
    mottle_ramp.color_ramp.elements[0].position = 0.25
    mottle_ramp.color_ramp.elements[0].color = (0.94, 0.89, 0.88, 1.0)
    mottle_ramp.color_ramp.elements[1].position = 0.78
    mottle_ramp.color_ramp.elements[1].color = (1.03, 1.01, 0.99, 1.0)
    nt.links.new(n_mottle.outputs["Fac"], mottle_ramp.inputs["Fac"])

    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.blend_type = "MULTIPLY"
    mix_col.inputs["Factor"].default_value = 0.55
    mix_col.location = (-100, 140)
    nt.links.new(attr.outputs["Color"], mix_col.inputs[6])
    nt.links.new(mottle_ramp.outputs["Color"], mix_col.inputs[7])
    nt.links.new(mix_col.outputs[2], bsdf.inputs["Base Color"])

    # Fine dermal micro-pore bump (260x procedural noise)
    n_pore = nt.nodes.new("ShaderNodeTexNoise")
    n_pore.location = (-520, -220)
    n_pore.inputs["Scale"].default_value = 260.0
    n_pore.inputs["Detail"].default_value = 8.0
    n_pore.inputs["Roughness"].default_value = 0.58
    nt.links.new(tc.outputs["Object"], n_pore.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.location = (-140, -220)
    bump.inputs["Strength"].default_value = 0.032
    bump.inputs["Distance"].default_value = 0.0012
    nt.links.new(n_pore.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Slight roughness variation (natural matte cheeks vs slightly oilier T-zone; avoids shiny plastic forehead)
    r_map = nt.nodes.new("ShaderNodeMapRange")
    r_map.location = (-140, -40)
    r_map.inputs["From Min"].default_value = 0.3
    r_map.inputs["From Max"].default_value = 0.7
    r_map.inputs["To Min"].default_value = 0.44
    r_map.inputs["To Max"].default_value = 0.54
    nt.links.new(n_mottle.outputs["Fac"], r_map.inputs["Value"])
    nt.links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])

    _set_input(bsdf, "Subsurface Weight", 0.08)
    _set_input(bsdf, "Subsurface Radius", (1.0, 0.32, 0.18))
    _set_input(bsdf, "Subsurface Scale", 0.002)
    _set_input(bsdf, "Specular IOR Level", 0.42)
    _set_input(bsdf, "Sheen Weight", 0.18)
    _set_input(bsdf, "Sheen Roughness", 0.55)
    _set_input(bsdf, "Sheen Tint", (0.95, 0.62, 0.48, 1.0))
    _set_input(bsdf, "Coat Weight", 0.0)
    return mat


def _ensure_gltf_settings_group():
    """Return a clean ``glTF Material Output`` node group exposing an Occlusion socket for GLB/USDZ export."""
    ng = bpy.data.node_groups.get("glTF Material Output")
    if ng is None:
        ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
    has_occ = False
    try:
        has_occ = any(
            getattr(item, "name", "") == "Occlusion" and getattr(item, "in_out", "") == "INPUT"
            for item in ng.interface.items_tree
        )
    except Exception:
        has_occ = False
    if not has_occ:
        try:
            ng.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        except Exception:
            pass
    return ng


def ensure_pbr_skin_material(
    name,
    img_albedo,
    img_normal,
    img_rough,
    img_ao=None,
    *,
    ao_strength=0.45,
    normal_strength=0.45,
    owner_uid=None,
):
    """Build a photorealistic relightable 4-map PBR skin shader (Base Color, Normal, Roughness, AO) on UDIM 1001.

    Note: ``img_ao`` already carries the calibrated ``ao_strength`` attenuation baked into its pixels so Blender
    viewport Multiply (Factor=1.0) and glTF 2.0 ``occlusionTexture`` (strength=1.0) match 1:1 identically!
    """
    existing = bpy.data.materials.get(name)
    if existing is not None:
        rec_owner = str(existing.get("angelo_gnm_owner_uid", "") or "")
        if owner_uid and rec_owner and rec_owner != str(owner_uid):
            mat = bpy.data.materials.new(name)
        elif owner_uid and not rec_owner and existing.users > 0:
            # Never clobber an unowned artist-authored material with a colliding name
            mat = bpy.data.materials.new(name)
        else:
            mat = existing
    else:
        mat = bpy.data.materials.new(name)
    if owner_uid:
        mat["angelo_gnm_owner_uid"] = str(owner_uid)
    nt, bsdf, out = _reset_principled(mat)
    out.location = (560, 0)
    bsdf.location = (220, 0)

    tex_c = nt.nodes.new("ShaderNodeTexImage")
    tex_c.name = "Angelo_Skin_BaseColor"
    tex_c.image = img_albedo
    tex_c.location = (-460, 260)

    if img_ao is not None:
        tex_ao = nt.nodes.new("ShaderNodeTexImage")
        tex_ao.name = "Angelo_Skin_AO"
        tex_ao.image = img_ao
        tex_ao.location = (-460, 20)

        mix_ao = nt.nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.blend_type = "MULTIPLY"
        # Single-applied AO: img_ao is pre-scaled by ao_strength so Factor=1.0 gives exact 1:1 EEVEE/Cycles/glTF parity!
        mix_ao.inputs["Factor"].default_value = 1.0
        mix_ao.location = (-120, 180)
        nt.links.new(tex_c.outputs["Color"], mix_ao.inputs[6])
        nt.links.new(tex_ao.outputs["Color"], mix_ao.inputs[7])
        nt.links.new(mix_ao.outputs[2], bsdf.inputs["Base Color"])

        # Wire standard Blender glTF exporter Occlusion group so GLB exports embed occlusionTexture cleanly!
        gltf_grp = _ensure_gltf_settings_group()
        gnode = nt.nodes.new("ShaderNodeGroup")
        gnode.node_tree = gltf_grp
        gnode.name = "glTF Settings"
        gnode.location = (220, -340)
        if "Occlusion" in gnode.inputs:
            nt.links.new(tex_ao.outputs["Color"], gnode.inputs["Occlusion"])
    else:
        nt.links.new(tex_c.outputs["Color"], bsdf.inputs["Base Color"])

    tex_r = nt.nodes.new("ShaderNodeTexImage")
    tex_r.name = "Angelo_Skin_Roughness"
    tex_r.image = img_rough
    tex_r.location = (-460, -220)
    nt.links.new(tex_r.outputs["Color"], bsdf.inputs["Roughness"])

    tex_n = nt.nodes.new("ShaderNodeTexImage")
    tex_n.name = "Angelo_Skin_Normal"
    tex_n.image = img_normal
    tex_n.location = (-460, -480)
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.location = (-120, -440)
    nmap.inputs["Strength"].default_value = float(max(0.0, min(2.0, normal_strength)))
    nt.links.new(tex_n.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    _set_input(bsdf, "Subsurface Weight", 0.14)
    _set_input(bsdf, "Subsurface Radius", (1.0, 0.32, 0.18))
    _set_input(bsdf, "Subsurface Scale", 0.004)
    _set_input(bsdf, "Specular IOR Level", 0.42)
    _set_input(bsdf, "Sheen Weight", 0.12)
    _set_input(bsdf, "Sheen Roughness", 0.55)
    _set_input(bsdf, "Sheen Tint", (0.95, 0.62, 0.48, 1.0))
    _set_input(bsdf, "Coat Weight", 0.0)
    return mat


def ensure_eyeball_complete_material(name="Angelo_GNM_Eyeball_Complete", iris_hue="HAZEL"):
    """All-in-one procedural eyeball shader (black pupil + fibrous colored iris + dark limbal ring + wet sclera)
    for spherical eyeball meshes facing local -Y (e.g., CC0 head_animation_realistic sclera shells)."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    nt, bsdf, _ = _reset_principled(mat)

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-1040, 0)
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-840, 80)
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])

    # Radial distance in XZ plane (perpendicular to -Y gaze axis); eyeball radius ~= 0.012m
    comb_xz = nt.nodes.new("ShaderNodeCombineXYZ")
    comb_xz.location = (-640, 120)
    nt.links.new(sep.outputs["X"], comb_xz.inputs["X"])
    nt.links.new(sep.outputs["Z"], comb_xz.inputs["Z"])

    vlen = nt.nodes.new("ShaderNodeVectorMath")
    vlen.operation = "LENGTH"
    vlen.location = (-460, 120)
    nt.links.new(comb_xz.outputs["Vector"], vlen.inputs[0])

    # Only front hemisphere (Y < 0) shows iris/pupil; back hemisphere stays sclera
    front_gt = nt.nodes.new("ShaderNodeMath")
    front_gt.operation = "LESS_THAN"
    front_gt.inputs[1].default_value = 0.0
    front_gt.location = (-640, -60)
    nt.links.new(sep.outputs["Y"], front_gt.inputs[0])

    # Map radius [0, 0.0075] -> [0, 1] (back of eye pushed to 1.0 -> white sclera)
    rmap = nt.nodes.new("ShaderNodeMapRange")
    rmap.clamp = True
    rmap.location = (-280, 120)
    rmap.inputs["From Min"].default_value = 0.0
    rmap.inputs["From Max"].default_value = 0.0072
    rmap.inputs["To Min"].default_value = 0.0
    rmap.inputs["To Max"].default_value = 1.0
    nt.links.new(vlen.outputs["Value"], rmap.inputs["Value"])

    # Combine with front mask: if back hemisphere (0.0), force t=1.0 (sclera)
    mix_t = nt.nodes.new("ShaderNodeMix")
    mix_t.data_type = "FLOAT"
    mix_t.location = (-100, 120)
    mix_t.inputs[2].default_value = 1.0
    nt.links.new(front_gt.outputs["Value"], mix_t.inputs["Factor"])
    nt.links.new(rmap.outputs["Result"], mix_t.inputs[3])

    palettes = {
        "HAZEL": ((0.06, 0.10, 0.08, 1.0), (0.18, 0.28, 0.22, 1.0), (0.03, 0.05, 0.05, 1.0)),
        "BLUE": ((0.05, 0.12, 0.22, 1.0), (0.15, 0.34, 0.48, 1.0), (0.03, 0.06, 0.11, 1.0)),
        "BROWN": ((0.06, 0.03, 0.015, 1.0), (0.20, 0.11, 0.05, 1.0), (0.03, 0.015, 0.01, 1.0)),
    }
    i_in, i_mid, limbal = palettes.get(str(iris_hue).upper(), palettes["HAZEL"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-100, -80)
    # 0..0.30: jet-black pupil | 0.33..0.68: rich iris | 0.72..0.80: dark limbal ring | 0.85..1.0: moist sclera
    e = ramp.color_ramp.elements
    e[0].position, e[0].color = 0.28, (0.005, 0.005, 0.007, 1.0)
    e[1].position, e[1].color = 0.35, i_in
    e.new(0.56).color = i_mid
    e.new(0.74).color = limbal
    e.new(0.84).color = (0.88, 0.85, 0.83, 1.0)
    nt.links.new(mix_t.outputs[0], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    _set_input(bsdf, "Roughness", 0.04)
    _set_input(bsdf, "Coat Weight", 1.0)
    _set_input(bsdf, "Coat Roughness", 0.015)
    return mat


def ensure_sclera_material(name="Angelo_GNM_Sclera_UDIM1002"):
    """Moist off-white realistic eyeball sclera."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    _nt, bsdf, _ = _reset_principled(mat)
    _set_input(bsdf, "Base Color", (0.89, 0.86, 0.84, 1.0))
    _set_input(bsdf, "Roughness", 0.07)
    _set_input(bsdf, "Subsurface Weight", 0.22)
    _set_input(bsdf, "Subsurface Radius", (1.0, 0.35, 0.25))
    _set_input(bsdf, "Subsurface Scale", 0.004)
    _set_input(bsdf, "Coat Weight", 0.90)
    _set_input(bsdf, "Coat Roughness", 0.02)
    return mat


def ensure_iris_material(name="Angelo_GNM_Iris_UDIM1002", iris_hue="HAZEL"):
    """Detailed procedural multi-ring human iris (dark limbal ring + fibrous radial stroma + inner ring)."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    nt, bsdf, _ = _reset_principled(mat)

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-780, 0)

    # Fine fibrous noise for iris crypts & stroma
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-500, 60)
    noise.inputs["Scale"].default_value = 85.0
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Roughness"].default_value = 0.65
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

    # Rich lifelike hazel-blue-amber iris palette
    palettes = {
        "HAZEL": ((0.06, 0.08, 0.07, 1.0), (0.14, 0.24, 0.20, 1.0), (0.38, 0.26, 0.12, 1.0)),
        "BLUE": ((0.05, 0.09, 0.15, 1.0), (0.14, 0.30, 0.44, 1.0), (0.34, 0.46, 0.48, 1.0)),
        "BROWN": ((0.05, 0.03, 0.02, 1.0), (0.18, 0.10, 0.05, 1.0), (0.32, 0.19, 0.09, 1.0)),
    }
    c0, c1, c2 = palettes.get(str(iris_hue).upper(), palettes["HAZEL"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-240, 60)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = c0
    e_mid = ramp.color_ramp.elements.new(0.55)
    e_mid.color = c1
    ramp.color_ramp.elements[2].position = 0.80
    ramp.color_ramp.elements[2].color = c2
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.location = (-160, -140)
    bump.inputs["Strength"].default_value = 0.14
    bump.inputs["Distance"].default_value = 0.001
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    _set_input(bsdf, "Roughness", 0.12)
    _set_input(bsdf, "Coat Weight", 0.75)
    _set_input(bsdf, "Coat Roughness", 0.03)
    return mat


def ensure_pupil_material(name="Angelo_GNM_Pupil_UDIM1002"):
    """Deep jet-black pupil cavity."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    _nt, bsdf, _ = _reset_principled(mat)
    _set_input(bsdf, "Base Color", (0.004, 0.004, 0.006, 1.0))
    _set_input(bsdf, "Roughness", 0.04)
    _set_input(bsdf, "Specular IOR Level", 0.2)
    return mat


def ensure_cornea_material(name="Angelo_GNM_Cornea_UDIM1003"):
    """Crystal-clear wet cornea shell producing crisp studio catchlights without hiding iris/pupil."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    _nt, bsdf, _ = _reset_principled(mat)
    _set_input(bsdf, "Base Color", (1.0, 1.0, 1.0, 1.0))
    _set_input(bsdf, "Roughness", 0.015)
    _set_input(bsdf, "IOR", 1.376)
    _set_input(bsdf, "Alpha", 0.07)
    _set_input(bsdf, "Coat Weight", 1.0)
    _set_input(bsdf, "Coat Roughness", 0.01)
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = False
    return mat


def ensure_teeth_material(name="Angelo_GNM_Teeth_UDIM1006"):
    """Natural warm ivory enamel teeth shader."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    _nt, bsdf, _ = _reset_principled(mat)
    _set_input(bsdf, "Base Color", (0.90, 0.87, 0.79, 1.0))
    _set_input(bsdf, "Roughness", 0.16)
    _set_input(bsdf, "Subsurface Weight", 0.16)
    _set_input(bsdf, "Subsurface Scale", 0.004)
    _set_input(bsdf, "Coat Weight", 0.65)
    _set_input(bsdf, "Coat Roughness", 0.08)
    return mat


def ensure_gums_material(name="Angelo_GNM_Gums_UDIM1006"):
    """Moist rosy oral gums & inner mouth mucosa."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    _nt, bsdf, _ = _reset_principled(mat)
    _set_input(bsdf, "Base Color", (0.58, 0.21, 0.23, 1.0))
    _set_input(bsdf, "Roughness", 0.24)
    _set_input(bsdf, "Subsurface Weight", 0.45)
    _set_input(bsdf, "Coat Weight", 0.35)
    _set_input(bsdf, "Coat Roughness", 0.12)
    return mat


def ensure_tongue_material(name="Angelo_GNM_Tongue_UDIM1007"):
    """Moist rosy tongue with fine micro-papillae bump."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    nt, bsdf, _ = _reset_principled(mat)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-600, -120)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-380, -120)
    noise.inputs["Scale"].default_value = 180.0
    noise.inputs["Detail"].default_value = 6.0
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.location = (-140, -120)
    bump.inputs["Strength"].default_value = 0.08
    bump.inputs["Distance"].default_value = 0.001
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    _set_input(bsdf, "Base Color", (0.62, 0.24, 0.27, 1.0))
    _set_input(bsdf, "Roughness", 0.28)
    _set_input(bsdf, "Subsurface Weight", 0.50)
    _set_input(bsdf, "Coat Weight", 0.30)
    return mat


def ensure_preview_green_material(name="Angelo_GNM_Preview_Green"):
    """Iconic matte-satin GNM green mannequin material for clear mocap body & facial readability."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    _nt, bsdf, _ = _reset_principled(mat)
    _set_input(bsdf, "Base Color", (0.14, 0.56, 0.28, 1.0))
    _set_input(bsdf, "Roughness", 0.42)
    _set_input(bsdf, "Specular IOR Level", 0.45)
    _set_input(bsdf, "Coat Weight", 0.08)
    _set_input(bsdf, "Coat Roughness", 0.35)
    return mat


def build_unified_gnm_materials(preset="NEUTRAL_ADULT"):
    """Return the ordered 8-slot material tuple matching GNM v4.0 region IDs 0..7."""
    base_rgb = PRESET_SKIN_TONES.get(str(preset).upper(), PRESET_SKIN_TONES["NEUTRAL_ADULT"])
    iris_hue = "BLUE" if str(preset).upper() == "YOUNG_FEMININE" else ("BROWN" if str(preset).upper() == "MATURE_MASCULINE" else "HAZEL")
    return (
        ensure_skin_material(base_color=base_rgb),  # 0: Skin
        ensure_sclera_material(),                   # 1: Sclera
        ensure_iris_material(iris_hue=iris_hue),    # 2: Iris
        ensure_pupil_material(),                    # 3: Pupil
        ensure_cornea_material(),                   # 4: Cornea (transparent glossy)
        ensure_teeth_material(),                    # 5: Teeth
        ensure_gums_material(),                     # 6: Gums / Mouth Sock
        ensure_tongue_material(),                   # 7: Tongue
    )


def paint_anatomical_skin_tint(mesh, verts, *, preset="NEUTRAL_ADULT", vgroups=None):
    """Populate per-vertex ``Angelo_SkinTint`` color attribute with lifelike complexion, lips, cheeks & brows."""
    nv = len(verts)
    if nv == 0:
        return
    base = np.array(PRESET_SKIN_TONES.get(str(preset).upper(), PRESET_SKIN_TONES["NEUTRAL_ADULT"]), dtype=np.float32)
    cols = np.empty((nv, 4), dtype=np.float32)
    cols[:, :3] = base[None, :]
    cols[:, 3] = 1.0

    x = verts[:, 0].astype(np.float32)
    y = verts[:, 1].astype(np.float32)
    z = verts[:, 2].astype(np.float32)

    if vgroups:
        def _g(k):
            arr = vgroups.get(k)
            return np.clip(arr.astype(np.float32), 0.0, 1.0) if arr is not None else np.zeros(nv, dtype=np.float32)

        # Natural rosy lips (linear RGB)
        lip_w = np.maximum(_g("upper_lip"), _g("lower_lip"))
        lip_rgb = np.array([0.28, 0.08, 0.07], dtype=np.float32)
        if str(preset).upper() == "YOUNG_FEMININE":
            lip_rgb = np.array([0.34, 0.08, 0.09], dtype=np.float32)
        cols[:, :3] = cols[:, :3] * (1.0 - 0.72 * lip_w[:, None]) + lip_rgb[None, :] * (0.72 * lip_w[:, None])

        # Soft natural eyebrow hair shading along brow arch (anchor Z to brow group centroid so Body & Head both work!)
        brow_raw = np.maximum(_g("left_brow_region"), _g("right_brow_region"))
        brow_idx = np.flatnonzero(brow_raw > 0.5)
        brow_z0 = float(np.median(z[brow_idx])) if len(brow_idx) else 0.091
        brow_band = brow_raw * np.exp(-((z - brow_z0) / 0.008) ** 2) * np.exp(-((np.abs(x) - 0.032) / 0.022) ** 2)
        brow_rgb = np.array([0.04, 0.025, 0.018], dtype=np.float32)
        if str(preset).upper() == "ELDER_CHARACTER":
            brow_rgb = np.array([0.22, 0.21, 0.20], dtype=np.float32)
        cols[:, :3] = cols[:, :3] * (1.0 - 0.62 * brow_band[:, None]) + brow_rgb[None, :] * (0.62 * brow_band[:, None])

        # Subtle warm blood-flow blush on cheeks, nose & ears
        blush = 0.22 * np.maximum(_g("left_cheek_region"), _g("right_cheek_region")) + 0.14 * _g("nose_region") + 0.16 * _g("ears")
        blush = np.clip(blush, 0.0, 0.30)
        warm = np.array([0.52, 0.16, 0.11], dtype=np.float32)
        cols[:, :3] = cols[:, :3] * (1.0 - blush[:, None]) + warm[None, :] * blush[:, None]

        # Subtle eyelid lash-line depth & dark mouth-sock interior
        eye_sock = _g("eye_sockets")
        cols[:, :3] *= (1.0 - 0.18 * eye_sock[:, None])
        msock = _g("mouth_sock")
        cols[:, :3] = cols[:, :3] * (1.0 - 0.85 * msock[:, None]) + np.array([0.06, 0.015, 0.018], dtype=np.float32)[None, :] * (0.85 * msock[:, None])

        # Slight warm-cool forehead/chin/neck shading gradient (head-only: skip on full body where z extends to 0 m)
        if float(z.max() - z.min()) < 0.60:
            neck_shade = np.clip((-0.075 - z) / 0.09, 0.0, 1.0)
            cols[:, :3] *= (1.0 - 0.10 * neck_shade[:, None])
    else:
        # Coordinate-calibrated anatomical tint for CC0 head_animation_realistic (Z-up, -Y forward)
        front = np.clip((-y - 0.04) / 0.07, 0.0, 1.0)
        lip_w = np.exp(-((z - (-0.007)) / 0.010) ** 2) * np.exp(-(x / 0.025) ** 2) * front
        lip_rgb = np.array([0.30, 0.08, 0.08], dtype=np.float32)
        cols[:, :3] = cols[:, :3] * (1.0 - 0.70 * lip_w[:, None]) + lip_rgb[None, :] * (0.70 * lip_w[:, None])

        brow_w = np.exp(-((z - 0.096) / 0.008) ** 2) * np.exp(-((np.abs(x) - 0.033) / 0.020) ** 2) * front
        brow_rgb = np.array([0.04, 0.025, 0.018], dtype=np.float32)
        cols[:, :3] = cols[:, :3] * (1.0 - 0.58 * brow_w[:, None]) + brow_rgb[None, :] * (0.58 * brow_w[:, None])

        cheek_w = np.exp(-((z - 0.042) / 0.028) ** 2) * np.exp(-((np.abs(x) - 0.044) / 0.024) ** 2) * front
        nose_w = np.exp(-((z - 0.036) / 0.022) ** 2) * np.exp(-(x / 0.015) ** 2) * front
        blush = np.clip(0.20 * cheek_w + 0.14 * nose_w, 0.0, 0.28)
        warm = np.array([0.52, 0.16, 0.11], dtype=np.float32)
        cols[:, :3] = cols[:, :3] * (1.0 - blush[:, None]) + warm[None, :] * blush[:, None]

        eye_w = np.exp(-((z - 0.072) / 0.011) ** 2) * np.exp(-((np.abs(x) - 0.032) / 0.016) ** 2) * front
        cols[:, :3] *= (1.0 - 0.18 * eye_w[:, None])

    ca = mesh.color_attributes.get(SKIN_TINT_ATTR)
    if ca is None:
        ca = mesh.color_attributes.new(name=SKIN_TINT_ATTR, type="FLOAT_COLOR", domain="POINT")
    ca.data.foreach_set("color", np.clip(cols, 0.0, 1.0).ravel())
