# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dual-output Blender 5.3 EEVEE + Cycles Cornea Eye material builder & graph validator."""

from __future__ import annotations

import json
import math

from .node_groups import (
    _math,
    _mix_c,
    _mix_f,
    _vmath,
    get_or_create_cornea_group,
)
from .optics import eye_anatomy_meters, pupil_half_axes
from .spec import resolve_eye_params

CORNEA_MAT_TAG = "angelo_cornea_eye_mat"
CORNEA_MAT_VERSION = 2
CORNEA_PARAMS_PROP = "angelo_cornea_params"

# Calibrated default caustic cone parameters matching Cycles ShaderNodeBsdfToon(DIFFUSE)
CAUSTIC_SIZE_DEFAULT = 0.38   # theta_max = 0.38 * pi/2 = 34.2 deg
CAUSTIC_SMOOTH_DEFAULT = 0.42  # theta_smooth = 0.42 * pi/2 = 37.8 deg


def _gray_col(tree, val, loc=(0, 0)):
    n = tree.nodes.new("ShaderNodeCombineColor")
    n.location = loc
    for ch in ("Red", "Green", "Blue"):
        if isinstance(val, (int, float)):
            n.inputs[ch].default_value = float(val)
        else:
            tree.links.new(val, n.inputs[ch])
    return n.outputs["Color"]


def _vec_scale_color(tree, color_sock, scalar_sock, loc=(0, 0)):
    """Unclamped linear RGB * scalar for HDR Light/Cycles BSDF Color sockets."""
    return _vmath(tree, "SCALE", color_sock, scale=scalar_sock, loc=loc)


def _is_editable_local(id_block) -> bool:
    if id_block is None:
        return False
    if getattr(id_block, "library", None) is not None:
        return False
    if getattr(id_block, "override_library", None) is not None:
        return False
    return True


def read_cornea_material_params(mat) -> dict | None:
    """Read stored resolved optical parameters from a tagged Cornea Eye material (or None)."""
    if mat is None:
        return None
    raw = mat.get(CORNEA_PARAMS_PROP)
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except ValueError:
            return None
    return None


def _material_matches(mat, frame_mode: str, shader_profile: str) -> bool:
    if mat is None or not _is_editable_local(mat):
        return False
    if mat.get(CORNEA_MAT_TAG) != CORNEA_MAT_VERSION:
        return False
    if mat.get("angelo_cornea_frame") != frame_mode or mat.get("angelo_cornea_profile") != shader_profile:
        return False
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        return False
    return (
        nt.nodes.get("CorneaFrame") is not None
        and nt.nodes.get("CorneaRefract") is not None
        and nt.nodes.get("CorneaShade") is not None
    )


def _populate_cornea_material(mat, *, frame_mode: str, shader_profile: str, context=None):
    """Build single-refraction dual EEVEE (Principled + LightAccumulation) & CYCLES (Principled + Toon + Glossy) tree."""
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = True

    frame_kind = "FRAME_OBJECT" if frame_mode == "OBJECT" else "FRAME_UV"
    ng_frame = get_or_create_cornea_group(frame_kind, context=context)
    ng_refract = get_or_create_cornea_group("REFRACT", context=context)
    ng_shade = get_or_create_cornea_group("SHADE", context=context)

    g_frame = nt.nodes.new("ShaderNodeGroup")
    g_frame.node_tree = ng_frame
    g_frame.name = g_frame.label = "CorneaFrame"
    g_frame.location = (-1360, 120)

    # Single refraction pass (acyclic: Frame -> Refract -> IrisImageTex -> Shade)
    g_ref = nt.nodes.new("ShaderNodeGroup")
    g_ref.node_tree = ng_refract
    g_ref.name = g_ref.label = "CorneaRefract"
    g_ref.location = (-980, 120)
    for sname in ("Cornea Normal", "View Vector", "Gaze F", "Axis Eu", "Axis Ev", "Lateral S", "Height H", "Front Mask"):
        nt.links.new(g_frame.outputs[sname], g_ref.inputs[sname])

    tex_iris = nt.nodes.new("ShaderNodeTexImage")
    tex_iris.name = tex_iris.label = "IrisImageTex"
    tex_iris.extension = "EXTEND"
    tex_iris.location = (-720, -260)
    nt.links.new(g_ref.outputs["Iris UV"], tex_iris.inputs["Vector"])

    g_shade = nt.nodes.new("ShaderNodeGroup")
    g_shade.node_tree = ng_shade
    g_shade.name = g_shade.label = "CorneaShade"
    g_shade.location = (-460, 120)
    for sname in ("Rho", "Q Stroma", "Dir U", "Dir V", "Pupil Mask", "Sclera Mask"):
        nt.links.new(g_ref.outputs[sname], g_shade.inputs[sname])
    nt.links.new(tex_iris.outputs["Color"], g_shade.inputs["Iris Image Color"])

    # Shared parameter Value / RGB control nodes
    val_caustic = nt.nodes.new("ShaderNodeValue")
    val_caustic.name = val_caustic.label = "CausticStrength"
    val_caustic.location = (-680, -540)

    val_retro = nt.nodes.new("ShaderNodeValue")
    val_retro.name = val_retro.label = "EyeshineStrength"
    val_retro.location = (-680, -640)

    val_retro_r = nt.nodes.new("ShaderNodeValue")
    val_retro_r.name = val_retro_r.label = "EyeshineRoughness"
    val_retro_r.location = (-680, -740)

    val_bake = nt.nodes.new("ShaderNodeValue")
    val_bake.name = val_bake.label = "BakeView"
    val_bake.location = (-1600, -140)
    nt.links.new(val_bake.outputs["Value"], g_frame.inputs["Bake View"])

    rgb_tapetum = nt.nodes.new("ShaderNodeRGB")
    rgb_tapetum.name = rgb_tapetum.label = "TapetumColor"
    rgb_tapetum.location = (-680, -860)

    # 1. Shared Principled BSDF (wet coat + refracted base + near-binary sclera SSS + Specular=0!)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name = bsdf.label = "CorneaPrincipled"
    bsdf.location = (-80, 220)
    nt.links.new(g_shade.outputs["Base Color"], bsdf.inputs["Base Color"])
    nt.links.new(g_ref.outputs["Shading Normal"], bsdf.inputs["Normal"])
    rough_mix = _mix_f(nt, g_ref.outputs["Sclera Mask"], 0.14, 0.07, loc=(-280, 140))
    nt.links.new(rough_mix, bsdf.inputs["Roughness"])
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.0
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 1.0
    if "Coat IOR" in bsdf.inputs:
        bsdf.inputs["Coat IOR"].default_value = 1.376
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.025
    if "Coat Normal" in bsdf.inputs:
        nt.links.new(g_frame.outputs["Cornea Normal"], bsdf.inputs["Coat Normal"])
    if "Subsurface Weight" in bsdf.inputs:
        sss_bin = _math(nt, "MULTIPLY", _math(nt, "GREATER_THAN", g_ref.outputs["Sclera Mask"], 0.55), 0.22, loc=(-280, 20))
        nt.links.new(sss_bin, bsdf.inputs["Subsurface Weight"])
    if "Subsurface Radius" in bsdf.inputs:
        bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.35, 0.25)
    if "Subsurface Scale" in bsdf.inputs:
        bsdf.inputs["Subsurface Scale"].default_value = 0.004

    # 2. Shared Fresnel-transmitted masks (strictly outside lighting loop; clamped [0, 1])
    live_gate = _math(nt, "SUBTRACT", 1.0, val_bake.outputs["Value"], clamp=True, loc=(-360, -420))
    om_f = _math(nt, "SUBTRACT", 1.0, g_ref.outputs["Fresnel"], clamp=True, loc=(-360, -300))
    iris_only = _math(nt, "MULTIPLY", _math(ng_s := nt, "SUBTRACT", 1.0, g_ref.outputs["Pupil Mask"], clamp=True), _math(ng_s, "SUBTRACT", 1.0, g_ref.outputs["Sclera Mask"], clamp=True), clamp=True, loc=(-360, -180))
    caustic_mask = _math(nt, "MULTIPLY", iris_only, om_f, clamp=True, loc=(-180, -180))
    caustic_col_01 = _mix_c(nt, 1.0, g_shade.outputs["Iris Color"], _gray_col(nt, caustic_mask, loc=(-180, -280)), blend="MULTIPLY", clamp_result=True, loc=(40, -180))

    trans2 = _math(nt, "MULTIPLY", om_f, om_f, clamp=True, loc=(-180, -320))
    retro_mask = _math(nt, "MULTIPLY", g_ref.outputs["Pupil Mask"], trans2, clamp=True, loc=(-20, -320))
    retro_col_01 = _mix_c(nt, 1.0, rgb_tapetum.outputs["Color"], _gray_col(nt, retro_mask, loc=(-20, -420)), blend="MULTIPLY", clamp_result=True, loc=(140, -320))

    # 3. EEVEE per-light lobes (Principled + AddShader(LightAccumulation)); NO Position links, clamped acos!
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    geom.name = geom.label = "CorneaViewGeom"
    geom.location = (-360, -680)

    le_dir = nt.nodes.new("ShaderNodeLightEvaluation")
    le_dir.name = le_dir.label = "EyeLightDir"
    le_dir.mode = "DIFFUSE"
    le_dir.location = (-120, -560)

    le_perp = nt.nodes.new("ShaderNodeLightEvaluation")
    le_perp.name = le_perp.label = "EyeLightPerp"
    le_perp.mode = "DIFFUSE"
    le_perp.location = (80, -560)
    nt.links.new(le_dir.outputs["Direction"], le_perp.inputs["Normal"])

    le_retro = nt.nodes.new("ShaderNodeLightEvaluation")
    le_retro.name = le_retro.label = "EyeLightRetro"
    le_retro.mode = "GLOSSY"
    le_retro.location = (80, -820)
    nt.links.new(geom.outputs["Incoming"], le_retro.inputs["Normal"])
    nt.links.new(val_retro_r.outputs["Value"], le_retro.inputs["Roughness"])

    linfo = nt.nodes.new("ShaderNodeLightInfo")
    linfo.name = linfo.label = "EyeLightInfo"
    linfo.location = (-120, -760)

    sray = nt.nodes.new("ShaderNodeShadowRaycast")
    sray.name = sray.label = "EyeShadow"
    sray.inputs["Softness"].default_value = 0.02
    sray.location = (-120, -920)
    sh_bw = nt.nodes.new("ShaderNodeRGBToBW")
    sh_bw.location = (80, -960)
    nt.links.new(sray.outputs["Color"], sh_bw.inputs["Color"])

    vis_w = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", linfo.outputs["Power"], le_dir.outputs["Mask"]), sh_bw.outputs["Val"], loc=(260, -700))
    e_perp = _math(nt, "MULTIPLY", vis_w, le_perp.outputs["Factor"], loc=(420, -580))

    nl_raw = _vmath(nt, "DOT_PRODUCT", g_ref.outputs["Caustic Normal"], le_dir.outputs["Direction"], loc=(260, -440))
    nl_clamped = _math(nt, "MINIMUM", _math(nt, "MAXIMUM", nl_raw, -1.0, loc=(420, -440)), 1.0, name="CausticAcosClamp", loc=(560, -440))

    if shader_profile == "RUNTIME_PREVIEW":
        # Energy-normalized Phong/pow lobes matching exported Unity/Godot/Three.js shaders
        caustic_lobe = _math(nt, "POWER", _math(nt, "MAXIMUM", nl_clamped, 0.0), 4.0, loc=(740, -440))
        caustic_scalar = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", e_perp, caustic_lobe), _math(nt, "MULTIPLY", val_caustic.outputs["Value"], live_gate), loc=(920, -480))
        lv_clamped = _math(nt, "MAXIMUM", _vmath(nt, "DOT_PRODUCT", le_dir.outputs["Direction"], geom.outputs["Incoming"], loc=(420, -860)), 0.0, clamp=True, loc=(580, -860))
        retro_p = _mix_f(nt, val_retro_r.outputs["Value"], 48.0, 6.0, loc=(580, -980))
        retro_norm = _math(nt, "MULTIPLY", _math(nt, "ADD", retro_p, 2.0), 0.5, loc=(740, -980))
        retro_scalar = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", e_perp, _math(nt, "MULTIPLY", retro_norm, _math(nt, "POWER", lv_clamped, retro_p))), _math(nt, "MULTIPLY", val_retro.outputs["Value"], live_gate), loc=(940, -840))
    else:
        theta = _math(nt, "ARCCOSINE", nl_clamped, name="CausticTheta", loc=(720, -440))
        theta_max = CAUSTIC_SIZE_DEFAULT * (0.5 * math.pi)
        theta_sm = CAUSTIC_SMOOTH_DEFAULT * (0.5 * math.pi)
        sample_ang = min(theta_max + theta_sm, 0.5 * math.pi)
        toon_norm = 1.0 / max(2.0 * (1.0 - math.cos(sample_ang)), 1e-4)
        mr_is = nt.nodes.new("ShaderNodeMapRange")
        mr_is.clamp = True
        mr_is.interpolation_type = "LINEAR"
        mr_is.location = (880, -440)
        mr_is.inputs["From Min"].default_value = theta_max
        mr_is.inputs["From Max"].default_value = theta_max + max(theta_sm, 1e-4)
        mr_is.inputs["To Min"].default_value = 1.0
        mr_is.inputs["To Max"].default_value = 0.0
        nt.links.new(theta, mr_is.inputs["Value"])
        pos_hemi = _math(nt, "GREATER_THAN", nl_clamped, 0.0, loc=(880, -580))
        is_theta = _math(nt, "MULTIPLY", mr_is.outputs["Result"], pos_hemi, loc=(1040, -480))
        caustic_gain = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", val_caustic.outputs["Value"], toon_norm), live_gate, loc=(720, -640))
        caustic_scalar = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", e_perp, is_theta), caustic_gain, loc=(1200, -480))

        retro_rad = _math(nt, "MULTIPLY", vis_w, le_retro.outputs["Factor"], loc=(580, -820))
        retro_gain = _math(nt, "MULTIPLY", val_retro.outputs["Value"], live_gate, loc=(740, -900))
        retro_scalar = _math(nt, "MULTIPLY", retro_rad, retro_gain, loc=(1040, -820))

    diff_light = _vec_scale_color(nt, linfo.outputs["Color"], caustic_scalar, loc=(1360, -460))
    gloss_light = _vec_scale_color(nt, linfo.outputs["Color"], retro_scalar, loc=(1360, -800))

    la = nt.nodes.new("ShaderNodeLightAccumulation")
    la.name = la.label = "CorneaLightAccum"
    la.location = (1560, -420)
    nt.links.new(diff_light, la.inputs["Diffuse Light"])
    nt.links.new(caustic_col_01, la.inputs["Diffuse Color"])
    nt.links.new(gloss_light, la.inputs["Glossy Light"])
    nt.links.new(retro_col_01, la.inputs["Glossy Color"])

    add_eevee = nt.nodes.new("ShaderNodeAddShader")
    add_eevee.name = add_eevee.label = "EEVEEAddLobes"
    add_eevee.location = (1800, 120)
    nt.links.new(bsdf.outputs["BSDF"], add_eevee.inputs[0])
    nt.links.new(la.outputs["Shader"], add_eevee.inputs[1])

    out_eevee = nt.nodes.new("ShaderNodeOutputMaterial")
    out_eevee.name = out_eevee.label = "Material Output (EEVEE)"
    out_eevee.target = "EEVEE"
    out_eevee.is_active_output = True
    out_eevee.location = (2020, 120)
    nt.links.new(add_eevee.outputs["Shader"], out_eevee.inputs["Surface"])

    # 4. CYCLES output: Principled + Toon(DIFFUSE, Normal=N_eff) + Glossy(GGX, Normal=Incoming) — ZERO OSL!
    # In RUNTIME_PREVIEW, scale Cycles Toon/Glossy softly to approximate the runtime Phong lobe energy.
    cyc_c_scale = 0.65 if shader_profile == "RUNTIME_PREVIEW" else 1.0
    cyc_r_scale = 0.35 if shader_profile == "RUNTIME_PREVIEW" else 1.0
    cyc_caustic_col = _vec_scale_color(nt, caustic_col_01, _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", val_caustic.outputs["Value"], cyc_c_scale), live_gate), loc=(420, 460))
    cyc_toon = nt.nodes.new("ShaderNodeBsdfToon")
    cyc_toon.name = cyc_toon.label = "CyclesCausticToon"
    cyc_toon.component = "DIFFUSE"
    cyc_toon.inputs["Size"].default_value = CAUSTIC_SIZE_DEFAULT
    cyc_toon.inputs["Smooth"].default_value = CAUSTIC_SMOOTH_DEFAULT
    cyc_toon.location = (700, 460)
    nt.links.new(cyc_caustic_col, cyc_toon.inputs["Color"])
    nt.links.new(g_ref.outputs["Caustic Normal"], cyc_toon.inputs["Normal"])

    cyc_retro_col = _vec_scale_color(nt, retro_col_01, _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", val_retro.outputs["Value"], cyc_r_scale), live_gate), loc=(420, 680))
    cyc_retro = nt.nodes.new("ShaderNodeBsdfGlossy")
    cyc_retro.name = cyc_retro.label = "CyclesRetroGlossy"
    cyc_retro.distribution = "GGX"
    cyc_retro.location = (700, 680)
    nt.links.new(cyc_retro_col, cyc_retro.inputs["Color"])
    nt.links.new(val_retro_r.outputs["Value"], cyc_retro.inputs["Roughness"])
    nt.links.new(geom.outputs["Incoming"], cyc_retro.inputs["Normal"])

    add_c1 = nt.nodes.new("ShaderNodeAddShader")
    add_c1.location = (1040, 420)
    nt.links.new(bsdf.outputs["BSDF"], add_c1.inputs[0])
    nt.links.new(cyc_toon.outputs["BSDF"], add_c1.inputs[1])

    add_c2 = nt.nodes.new("ShaderNodeAddShader")
    add_c2.location = (1280, 480)
    nt.links.new(add_c1.outputs["Shader"], add_c2.inputs[0])
    nt.links.new(cyc_retro.outputs["BSDF"], add_c2.inputs[1])

    out_cycles = nt.nodes.new("ShaderNodeOutputMaterial")
    out_cycles.name = out_cycles.label = "Material Output (Cycles)"
    out_cycles.target = "CYCLES"
    out_cycles.location = (1540, 480)
    nt.links.new(add_c2.outputs["Shader"], out_cycles.inputs["Surface"])

    mat[CORNEA_MAT_TAG] = CORNEA_MAT_VERSION
    mat["angelo_cornea_frame"] = frame_mode
    mat["angelo_cornea_profile"] = shader_profile


def apply_params_to_cornea_material(mat, params: dict, *, iris_image=None, bake_view: bool = False, preserve_existing: bool = True):
    """Write optical, preset & texture parameters onto a built Cornea Eye material instance."""
    existing_p = read_cornea_material_params(mat) if preserve_existing else None
    p = resolve_eye_params(params, base_params=existing_p)
    anat = eye_anatomy_meters(p)
    ha, hb = pupil_half_axes(p["pupil_dilation"], p["pupil_shape"])
    sh_id = 0.0 if p["pupil_shape"] == "ROUND" else (1.0 if p["pupil_shape"] == "SLIT_V" else 2.0)

    nt = mat.node_tree
    g_frame = nt.nodes.get("CorneaFrame")
    g_ref = nt.nodes.get("CorneaRefract")
    g_shade = nt.nodes.get("CorneaShade")
    bsdf = nt.nodes.get("CorneaPrincipled")
    tex_iris = nt.nodes.get("IrisImageTex")

    frame_vals = {
        "Limbus Radius": anat["r_l"],
        "Cornea Radius": anat["r_c"],
        "Cornea Center A": anat["a_cc"],
        "Iris Plane A": anat["a_i"],
    }
    if g_frame is not None:
        for k, v in frame_vals.items():
            if k in g_frame.inputs:
                g_frame.inputs[k].default_value = float(v)

    bowl_depth = max(0.0, float(p["bowl_curvature"])) * 0.25 * anat["r_l"]
    has_img = iris_image is not None or (tex_iris is not None and tex_iris.image is not None)
    if iris_image is not None and tex_iris is not None:
        tex_iris.image = iris_image
        has_img = True
    img_w = float(p["iris_image_weight"]) if has_img else 0.0
    p["iris_image_weight"] = img_w

    refract_vals = {
        "Cornea IOR": float(p["ior"]),
        "Limbus Radius": anat["r_l"],
        "Bowl Depth": bowl_depth,
        "Bowl Curvature": float(p["bowl_curvature"]),
        "Tau Max": anat["tau_max"],
        "Pupil A": ha,
        "Pupil B": hb,
        "Pupil Shape": sh_id,
        "Pupil Softness": float(p.get("pupil_softness", 0.024)),
        "Pupil Ref": float(p["iris_pupil_ref"]),
        "Mirror Iris": 1.0 if p["mirror_iris"] else 0.0,
    }
    if g_ref is not None:
        for k, v in refract_vals.items():
            if k in g_ref.inputs and not g_ref.inputs[k].is_linked:
                g_ref.inputs[k].default_value = v

    shade_vals = {
        "Iris Inner": (*p["iris_inner"], 1.0),
        "Iris Outer": (*p["iris_outer"], 1.0),
        "Limbal Color": (*p["limbal_color"], 1.0),
        "Sclera Color": (*p["sclera_color"], 1.0),
        "Sclera Redness": float(p["sclera_redness"]),
        "Iris Image Weight": img_w,
    }
    if g_shade is not None:
        for k, v in shade_vals.items():
            if k in g_shade.inputs and not g_shade.inputs[k].is_linked:
                g_shade.inputs[k].default_value = v

    if bsdf is not None:
        if "Coat IOR" in bsdf.inputs:
            bsdf.inputs["Coat IOR"].default_value = float(p["ior"])
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = float(p["cornea_roughness"])

    for nname, val in (
        ("CausticStrength", float(p["caustic_strength"])),
        ("EyeshineStrength", float(p["eyeshine_strength"])),
        ("EyeshineRoughness", float(p["eyeshine_roughness"])),
        ("BakeView", 1.0 if bake_view else 0.0),
    ):
        nd = nt.nodes.get(nname)
        if nd is not None:
            nd.outputs["Value"].default_value = val

    rgb_tap = nt.nodes.get("TapetumColor")
    if rgb_tap is not None:
        rgb_tap.outputs["Color"].default_value = (*p["tapetum_color"], 1.0)

    mat["angelo_cornea_preset"] = p["preset"]
    mat[CORNEA_PARAMS_PROP] = json.dumps(p, sort_keys=True)
    return p


def build_or_update_cornea_eye_material(
    name: str,
    params: dict,
    *,
    frame_mode: str = "UV",
    existing_material=None,
    iris_image=None,
    context=None,
    preserve_existing: bool = True,
):
    """Create a fresh Cornea Eye material or idempotently update an existing tagged local one."""
    import bpy

    base_p = read_cornea_material_params(existing_material) if (preserve_existing and existing_material is not None) else None
    p = resolve_eye_params(params, base_params=base_p)
    profile = p["shader_profile"]
    fmode = "OBJECT" if str(frame_mode).upper() == "OBJECT" else "UV"

    prev_img = None
    if existing_material is not None and getattr(existing_material, "node_tree", None) is not None:
        ti = existing_material.node_tree.nodes.get("IrisImageTex")
        if ti is not None and ti.image is not None:
            prev_img = ti.image

    mat = None
    if existing_material is not None and _material_matches(existing_material, fmode, profile):
        mat = existing_material
    elif existing_material is not None and _is_editable_local(existing_material) and existing_material.get(CORNEA_MAT_TAG) is not None:
        mat = existing_material
        _populate_cornea_material(mat, frame_mode=fmode, shader_profile=profile, context=context)
    else:
        cand = bpy.data.materials.get(name)
        if cand is not None and _material_matches(cand, fmode, profile):
            mat = cand
        else:
            mat = bpy.data.materials.new(name=name)
            mat.use_fake_user = False
            if context is not None and hasattr(context, "track_id"):
                context.track_id(mat)
            _populate_cornea_material(mat, frame_mode=fmode, shader_profile=profile, context=context)

    effective_img = iris_image if iris_image is not None else prev_img
    apply_params_to_cornea_material(mat, params, iris_image=effective_img, bake_view=False, preserve_existing=preserve_existing)
    return mat


from .node_groups_shade import export_flattened_material_graph  # noqa: E402, F401


__all__ = (
    "CAUSTIC_SIZE_DEFAULT",
    "CAUSTIC_SMOOTH_DEFAULT",
    "CORNEA_MAT_TAG",
    "CORNEA_MAT_VERSION",
    "CORNEA_PARAMS_PROP",
    "apply_params_to_cornea_material",
    "build_or_update_cornea_eye_material",
    "export_flattened_material_graph",
    "read_cornea_material_params",
)
