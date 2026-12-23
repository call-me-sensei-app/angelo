# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dynamic light-driven Anime Hair HM shader node group, material acquisition, and wiring."""

import bpy

from . import (
    hair_hm_spec as hspec,
    hair_strand_ops as sops,
    hair_texture_spec as tex_v1_spec,
    material_display_sync,
)
from .hair_hm_gizmo import _attach_hm_light_drivers, _light_obj_direction


def _acquire_hm_material(obj, slot_index, *, stage=None, require_existing_hm=False):
    mesh = obj.data
    old, _link = sops.get_slot_material(obj, slot_index)
    if require_existing_hm and (old is None or hspec.HM_PROP not in old):
        return None, slot_index

    if stage is not None:
        if old is not None and old in stage.owned_ids and old.users <= 1 and (hspec.HM_PROP in old or require_existing_hm):
            return old, slot_index
        if old is not None:
            from .action_materials import derived_material
            from .hair_sculpt_extrude import unique_name
            mat = derived_material(
                stage, old, unique_name(bpy.data.materials, f"{obj.name[:32]}_HairHM"), "hair_hm_studio",
            )
            sops.set_slot_material(obj, slot_index, mat)
            return mat, slot_index
        mat = bpy.data.materials.new(f"{obj.name[:32]}_HairHM")
        stage.track_id(mat)
        if mat.node_tree is not None:
            stage.owned_ids.add(mat.node_tree)
        if len(obj.material_slots) == 0 and len(mesh.materials) == 0:
            mesh.materials.append(mat)
            return mat, 0
        sops.set_slot_material(obj, slot_index, mat)
        return mat, slot_index

    if len(obj.material_slots) == 0 and len(mesh.materials) == 0:
        mat = bpy.data.materials.new(f"{obj.name[:32]}_HairHM")
        mesh.materials.append(mat)
        return mat, 0
    if old is None:
        mat = bpy.data.materials.new(f"{obj.name[:32]}_HairHM")
        sops.set_slot_material(obj, slot_index, mat)
        return mat, slot_index
    if old.users > 1:
        mat = old.copy()
        mat.name = f"{old.name[:38]}_HairHM"
        sops.set_slot_material(obj, slot_index, mat)
        return mat, slot_index
    return old, slot_index


# ---------------------------------------------------------------------------
# Dynamic Light-Driven Anime Hair HM Shader Node Group (EEVEE Next + Cycles)
# ---------------------------------------------------------------------------

def _add_group_socket(tree, name, in_out, socket_type, default=None):
    sock = tree.interface.new_socket(name=name, in_out=in_out, socket_type=socket_type)
    if default is not None and hasattr(sock, "default_value"):
        sock.default_value = default
    return sock


def _ng_math(ng, op, a=None, b=None, clamp=False):
    n = ng.nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = bool(clamp)
    for i, val in ((0, a), (1, b)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            n.inputs[i].default_value = float(val)
        else:
            ng.links.new(val, n.inputs[i])
    return n.outputs["Value"]


def _ng_vmath(ng, op, a=None, b=None):
    n = ng.nodes.new("ShaderNodeVectorMath")
    n.operation = op
    for i, val in ((0, a), (1, b)):
        if val is None:
            continue
        if isinstance(val, (tuple, list)):
            n.inputs[i].default_value = tuple(float(c) for c in val[:3])
        else:
            ng.links.new(val, n.inputs[i])
    return n.outputs["Value"] if op == "DOT_PRODUCT" else n.outputs["Vector"]


def _ng_mix_rgba(ng, fac, a, b, *, blend="MIX", clamp_res=False):
    n = ng.nodes.new("ShaderNodeMix")
    n.data_type = "RGBA"
    n.blend_type = blend
    n.clamp_factor = True
    n.clamp_result = bool(clamp_res)
    if isinstance(fac, (int, float)):
        n.inputs[0].default_value = float(fac)
    else:
        ng.links.new(fac, n.inputs[0])
    ng.links.new(a, n.inputs[6])
    ng.links.new(b, n.inputs[7])
    return n.outputs[2]


def _build_hair_hm_node_group(group_name, *, stage=None):
    """Build reusable Blender 5.3 Anime Hair HM Cel + Live Ring ShaderNodeTree."""
    ng = bpy.data.node_groups.new(group_name, "ShaderNodeTree")
    if stage is not None:
        stage.track_id(ng)

    _add_group_socket(ng, "BaseColor", "INPUT", "NodeSocketColor", (0.32, 0.24, 0.64, 1.0))
    _add_group_socket(ng, "ShadowColor", "INPUT", "NodeSocketColor", (0.15, 0.11, 0.36, 1.0))
    _add_group_socket(ng, "DeepShadowColor", "INPUT", "NodeSocketColor", (0.08, 0.06, 0.22, 1.0))
    _add_group_socket(ng, "RimColor", "INPUT", "NodeSocketColor", (0.94, 0.88, 1.0, 1.0))
    _add_group_socket(ng, "RimStrength", "INPUT", "NodeSocketFloat", 0.26)
    _add_group_socket(ng, "LightDir", "INPUT", "NodeSocketVector", (0.42, -0.68, 0.60))
    _add_group_socket(ng, "HMMap", "INPUT", "NodeSocketColor", (0.5, 0.5, 1.0, 1.0))
    _add_group_socket(ng, "HMOverlayValue", "INPUT", "NodeSocketColor", (0.5, 0.5, 0.5, 1.0))
    _add_group_socket(ng, "HMOverlayWeight", "INPUT", "NodeSocketFloat", 0.0)
    _add_group_socket(ng, "RingColor", "INPUT", "NodeSocketColor", (1.0, 0.94, 1.0, 1.0))
    _add_group_socket(ng, "RingMask", "INPUT", "NodeSocketFloat", 0.0)
    _add_group_socket(ng, "ShadowThreshold", "INPUT", "NodeSocketFloat", 0.48)
    _add_group_socket(ng, "ShadowSoftness", "INPUT", "NodeSocketFloat", 0.06)
    _add_group_socket(ng, "HMInfluence", "INPUT", "NodeSocketFloat", 0.68)
    _add_group_socket(ng, "RingIntensity", "INPUT", "NodeSocketFloat", 0.92)
    _add_group_socket(ng, "CelMix", "INPUT", "NodeSocketFloat", 0.85)
    _add_group_socket(ng, "Shader", "OUTPUT", "NodeSocketShader")

    g_in = ng.nodes.new("NodeGroupInput")
    g_out = ng.nodes.new("NodeGroupOutput")
    geom = ng.nodes.new("ShaderNodeNewGeometry")

    # Split HMMap (R = shadow threshold offset, G = ring shift, B = ring cavity gate)
    sep_hm = ng.nodes.new("ShaderNodeSeparateColor")
    ng.links.new(g_in.outputs["HMMap"], sep_hm.inputs["Color"])
    sep_ov = ng.nodes.new("ShaderNodeSeparateColor")
    ng.links.new(g_in.outputs["HMOverlayValue"], sep_ov.inputs["Color"])

    # Effective HM R blends base HM.R with painted HM shadow/highlight strokes by HMOverlayWeight
    hm_eff_mix = ng.nodes.new("ShaderNodeMix")
    hm_eff_mix.data_type = "FLOAT"
    hm_eff_mix.clamp_factor = True
    ng.links.new(g_in.outputs["HMOverlayWeight"], hm_eff_mix.inputs[0])
    ng.links.new(sep_hm.outputs["Red"], hm_eff_mix.inputs[2])
    ng.links.new(sep_ov.outputs["Red"], hm_eff_mix.inputs[3])
    hm_r = hm_eff_mix.outputs[0]

    # Half-Lambert shading using custom Hair Normals + live LightDir
    l_norm = _ng_vmath(ng, "NORMALIZE", g_in.outputs["LightDir"])
    ndotl = _ng_math(ng, "ADD", _ng_math(ng, "MULTIPLY", _ng_vmath(ng, "DOT_PRODUCT", geom.outputs["Normal"], l_norm), 0.5), 0.5)
    hm_delta = _ng_math(ng, "MULTIPLY", _ng_math(ng, "SUBTRACT", hm_r, 0.5), g_in.outputs["HMInfluence"])
    sig = _ng_math(ng, "ADD", ndotl, hm_delta)

    # Primary cel shadow step
    thr = g_in.outputs["ShadowThreshold"]
    soft = g_in.outputs["ShadowSoftness"]
    lit_mr = ng.nodes.new("ShaderNodeMapRange")
    lit_mr.clamp = True
    lit_mr.interpolation_type = "SMOOTHSTEP"
    ng.links.new(sig, lit_mr.inputs["Value"])
    ng.links.new(_ng_math(ng, "SUBTRACT", thr, soft), lit_mr.inputs["From Min"])
    ng.links.new(_ng_math(ng, "ADD", thr, soft), lit_mr.inputs["From Max"])
    lit_fac = lit_mr.outputs["Result"]

    # Secondary deeper crevice shadow band
    deep_mr = ng.nodes.new("ShaderNodeMapRange")
    deep_mr.clamp = True
    deep_mr.interpolation_type = "SMOOTHSTEP"
    ng.links.new(sig, deep_mr.inputs["Value"])
    ng.links.new(_ng_math(ng, "SUBTRACT", thr, _ng_math(ng, "ADD", soft, 0.24)), deep_mr.inputs["From Min"])
    ng.links.new(_ng_math(ng, "SUBTRACT", thr, _ng_math(ng, "SUBTRACT", 0.14, soft)), deep_mr.inputs["From Max"])
    sh_col = _ng_mix_rgba(ng, deep_mr.outputs["Result"], g_in.outputs["DeepShadowColor"], g_in.outputs["ShadowColor"])
    cel_col = _ng_mix_rgba(ng, lit_fac, sh_col, g_in.outputs["BaseColor"])

    # Live Ring highlight gated by HM.B cavity mask + lit side modulation
    lit_ring_gate = _ng_math(ng, "ADD", 0.32, _ng_math(ng, "MULTIPLY", lit_fac, 0.68), clamp=True)
    ring_fac = _ng_math(
        ng, "MULTIPLY",
        _ng_math(ng, "MULTIPLY", g_in.outputs["RingMask"], sep_hm.outputs["Blue"], clamp=True),
        _ng_math(ng, "MULTIPLY", g_in.outputs["RingIntensity"], lit_ring_gate),
        clamp=True,
    )
    with_ring = _ng_mix_rgba(ng, ring_fac, cel_col, g_in.outputs["RingColor"], blend="SCREEN", clamp_res=True)

    # Subtle Fresnel anime rim catchlight
    lw = ng.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.45
    rim_mr = ng.nodes.new("ShaderNodeMapRange")
    rim_mr.clamp = True
    rim_mr.interpolation_type = "SMOOTHSTEP"
    rim_mr.inputs["From Min"].default_value = 0.66
    rim_mr.inputs["From Max"].default_value = 0.92
    ng.links.new(lw.outputs["Facing"], rim_mr.inputs["Value"])
    rim_fac = _ng_math(
        ng, "MULTIPLY",
        _ng_math(ng, "MULTIPLY", rim_mr.outputs["Result"], g_in.outputs["RimStrength"], clamp=True),
        lit_ring_gate,
        clamp=True,
    )
    final_col = _ng_mix_rgba(ng, rim_fac, with_ring, g_in.outputs["RimColor"], blend="ADD", clamp_res=True)

    # Blend crisp anime Cel Emission with Principled BSDF (EEVEE Next + Cycles safe)
    bsdf = ng.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.65
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.20
    ng.links.new(final_col, bsdf.inputs["Base Color"])

    emit = ng.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 0.94
    ng.links.new(final_col, emit.inputs["Color"])

    mix_sh = ng.nodes.new("ShaderNodeMixShader")
    ng.links.new(g_in.outputs["CelMix"], mix_sh.inputs["Fac"])
    ng.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    ng.links.new(emit.outputs["Emission"], mix_sh.inputs[2])
    ng.links.new(mix_sh.outputs["Shader"], g_out.inputs["Shader"])
    return ng


def _wire_hm_shader(
    mat,
    recipe,
    uv_name,
    img_hm,
    img_hm_gray,
    img_ring,
    *,
    light_obj=None,
    stage=None,
):
    """Wire the dynamic Anime Hair HM shader graph onto ``mat`` (idempotent & non-destructive)."""
    mat.use_nodes = True
    tree = mat.node_tree

    out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out is None:
        out = tree.nodes.new("ShaderNodeOutputMaterial")
        out.location = (760, 0)

    # Preserve existing Hair Texture v1 (color & HM overlay) and v2 Albedo nodes if present!
    v1_color_node = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.get(tex_v1_spec.TEXTURE)), None)
    v1_hm_node = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.get(tex_v1_spec.HM_TEXTURE)), None)
    v2_albedo_node = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.get("angelo_hair_v2_slot") == "albedo"), None)

    # Remove prior managed HM nodes cleanly
    for n in list(tree.nodes):
        if n.get("angelo_hair_hm_node"):
            tree.nodes.remove(n)

    def _tag(node, loc, slot_key=None):
        node["angelo_hair_hm_node"] = True
        if slot_key:
            node["angelo_hair_hm_slot"] = slot_key
        node.location = loc
        return node

    uv_node = _tag(tree.nodes.new("ShaderNodeUVMap"), (-1180, 140))
    uv_node.uv_map = uv_name

    # HM Map image (R = Shadow, G = Ring Shift, B = Ring Cavity Gate)
    tex_hm = _tag(tree.nodes.new("ShaderNodeTexImage"), (-820, 220), "hm_map")
    tex_hm.image = img_hm
    tex_hm.label = "Hair HM Map"
    tree.links.new(uv_node.outputs["UV"], tex_hm.inputs["Vector"])

    # Muted grayscale HM preview cache node (keeps packed image owned by material across save/undo)
    tex_gray = _tag(tree.nodes.new("ShaderNodeTexImage"), (-1180, -140), "hm_gray")
    tex_gray.image = img_hm_gray
    tex_gray.label = "Hair HM Grayscale"
    tex_gray.mute = True
    tex_gray.hide = True

    # Dynamic Ring UV: shifts V live as LightDir / camera rotates ("Ring follows light"!)
    sep_uv = _tag(tree.nodes.new("ShaderNodeSeparateXYZ"), (-980, -40))
    tree.links.new(uv_node.outputs["UV"], sep_uv.inputs["Vector"])

    sep_hm_g = _tag(tree.nodes.new("ShaderNodeSeparateColor"), (-540, 220))
    tree.links.new(tex_hm.outputs["Color"], sep_hm_g.inputs["Color"])

    # Light-follow UV shift node (uses live LightDir.z + N·V + HM.G comb offset)
    geom = _tag(tree.nodes.new("ShaderNodeNewGeometry"), (-1180, -520))
    ndotv = _tag(tree.nodes.new("ShaderNodeVectorMath"), (-960, -520))
    ndotv.operation = "DOT_PRODUCT"
    tree.links.new(geom.outputs["Normal"], ndotv.inputs[0])
    tree.links.new(geom.outputs["Incoming"], ndotv.inputs[1])

    light_follow_val = _tag(tree.nodes.new("ShaderNodeValue"), (-980, -680))
    light_follow_val.label = "HM Light Follow"
    light_follow_val.outputs[0].default_value = float(
        next((l["light_follow"] for l in recipe["ring_layers"] if l["name"] == recipe["active_ring_layer"]), 0.55)
    )

    # Create the ShaderNodeGroup instance
    ng = _build_hair_hm_node_group(f"{mat.name[:34]}_HMGroup", stage=stage)
    gnode = _tag(tree.nodes.new("ShaderNodeGroup"), (280, 40))
    gnode.node_tree = ng
    gnode.label = "AngeloHairHM"
    gnode[hspec.HM_GROUP_TAG] = True

    ldir = _light_obj_direction(light_obj, tuple(recipe["light_dir"]))
    gnode.inputs["LightDir"].default_value = (ldir.x, ldir.y, ldir.z)
    driven = _attach_hm_light_drivers(tree, light_obj, gnode.inputs["LightDir"], tag_fn=_tag) if light_obj is not None else False

    # Feed live LightDir.z into Ring UV V-shift so rotating the gizmo visibly slides the Live Ring!
    sep_l = _tag(tree.nodes.new("ShaderNodeSeparateXYZ"), (-560, -360))
    if driven and gnode.inputs["LightDir"].is_linked:
        tree.links.new(gnode.inputs["LightDir"].links[0].from_socket, sep_l.inputs["Vector"])
    else:
        sep_l.inputs["Vector"].default_value = (ldir.x, ldir.y, ldir.z)

    lz_term = _tag(tree.nodes.new("ShaderNodeMath"), (-380, -360))
    lz_term.operation = "MULTIPLY_ADD"
    lz_term.inputs[1].default_value = 0.16
    lz_term.inputs[2].default_value = -0.09
    tree.links.new(sep_l.outputs["Z"], lz_term.inputs[0])

    nv_term = _tag(tree.nodes.new("ShaderNodeMath"), (-380, -520))
    nv_term.operation = "MULTIPLY_ADD"
    nv_term.inputs[1].default_value = 0.08
    nv_term.inputs[2].default_value = -0.04
    tree.links.new(ndotv.outputs["Value"], nv_term.inputs[0])

    dyn_sum = _tag(tree.nodes.new("ShaderNodeMath"), (-200, -440))
    dyn_sum.operation = "ADD"
    tree.links.new(lz_term.outputs["Value"], dyn_sum.inputs[0])
    tree.links.new(nv_term.outputs["Value"], dyn_sum.inputs[1])

    dyn_scaled = _tag(tree.nodes.new("ShaderNodeMath"), (-20, -440))
    dyn_scaled.operation = "MULTIPLY"
    tree.links.new(dyn_sum.outputs["Value"], dyn_scaled.inputs[0])
    tree.links.new(light_follow_val.outputs[0], dyn_scaled.inputs[1])

    g_shift = _tag(tree.nodes.new("ShaderNodeMath"), (-200, -200))
    g_shift.operation = "MULTIPLY_ADD"
    g_shift.inputs[1].default_value = 0.06
    g_shift.inputs[2].default_value = -0.03
    tree.links.new(sep_hm_g.outputs["Green"], g_shift.inputs[0])

    v_shifted = _tag(tree.nodes.new("ShaderNodeMath"), (-20, -140))
    v_shifted.operation = "ADD"
    tree.links.new(sep_uv.outputs["Y"], v_shifted.inputs[0])
    tree.links.new(dyn_scaled.outputs["Value"], v_shifted.inputs[1])

    v_final = _tag(tree.nodes.new("ShaderNodeMath"), (120, -140))
    v_final.operation = "ADD"
    v_final.use_clamp = True
    tree.links.new(v_shifted.outputs["Value"], v_final.inputs[0])
    tree.links.new(g_shift.outputs["Value"], v_final.inputs[1])

    ring_uv = _tag(tree.nodes.new("ShaderNodeCombineXYZ"), (-460, -40))
    tree.links.new(sep_uv.outputs["X"], ring_uv.inputs["X"])
    tree.links.new(v_final.outputs["Value"], ring_uv.inputs["Y"])

    tex_ring = _tag(tree.nodes.new("ShaderNodeTexImage"), (-240, -20), "ring_map")
    tex_ring.image = img_ring
    tex_ring.extension = "EXTEND"
    tex_ring.label = "Hair Live Ring"
    tree.links.new(ring_uv.outputs["Vector"], tex_ring.inputs["Vector"])

    # Wire group inputs
    gnode.inputs["BaseColor"].default_value = tuple(recipe["base_color"])
    gnode.inputs["ShadowColor"].default_value = tuple(recipe["shadow_color"])
    gnode.inputs["DeepShadowColor"].default_value = tuple(recipe["deep_shadow_color"])
    gnode.inputs["RimColor"].default_value = tuple(recipe["rim_color"])
    gnode.inputs["RimStrength"].default_value = float(recipe["rim_strength"])
    gnode.inputs["ShadowThreshold"].default_value = float(recipe["shadow_threshold"])
    gnode.inputs["ShadowSoftness"].default_value = float(recipe["shadow_softness"])
    gnode.inputs["HMInfluence"].default_value = float(recipe["hm_influence"])
    gnode.inputs["RingIntensity"].default_value = 1.0
    cel_mix = 0.38 if recipe["shader_mode"] == "HYBRID_BSDF" else float(recipe["cel_mix"])
    gnode.inputs["CelMix"].default_value = cel_mix

    tree.links.new(tex_hm.outputs["Color"], gnode.inputs["HMMap"])
    tree.links.new(tex_ring.outputs["Color"], gnode.inputs["RingColor"])
    tree.links.new(tex_ring.outputs["Alpha"], gnode.inputs["RingMask"])

    # Unify Hair Texture v2 Albedo & Hair Texture v1 Painted Color into HM BaseColor!
    if v2_albedo_node is not None and v2_albedo_node.image is not None:
        tree.links.new(v2_albedo_node.outputs["Color"], gnode.inputs["BaseColor"])
    if v1_color_node is not None and v1_color_node.image is not None:
        mix_v1 = _tag(tree.nodes.new("ShaderNodeMix"), (40, 260))
        mix_v1.data_type = "RGBA"
        mix_v1.blend_type = "MIX"
        mix_v1.clamp_factor = True
        mix_v1.label = "Hair Paint -> HM Base"
        if gnode.inputs["BaseColor"].is_linked:
            tree.links.new(gnode.inputs["BaseColor"].links[0].from_socket, mix_v1.inputs[6])
        else:
            mix_v1.inputs[6].default_value = tuple(recipe["base_color"])
        tree.links.new(v1_color_node.outputs["Alpha"], mix_v1.inputs[0])
        tree.links.new(v1_color_node.outputs["Color"], mix_v1.inputs[7])
        tree.links.new(mix_v1.outputs[2], gnode.inputs["BaseColor"])

    # Unify Hair Texture v1 painted HM Shadow layers!
    if v1_hm_node is not None and v1_hm_node.image is not None:
        tree.links.new(v1_hm_node.outputs["Color"], gnode.inputs["HMOverlayValue"])
        tree.links.new(v1_hm_node.outputs["Alpha"], gnode.inputs["HMOverlayWeight"])

    tree.links.new(gnode.outputs["Shader"], out.inputs["Surface"])

    # Sync VRM MToon metadata & solid display color
    if recipe["shader_mode"] == "VRM_MTOON" and hasattr(mat, "angelo_vrm_mtoon"):
        cfg = mat.angelo_vrm_mtoon
        cfg.use_custom = True
        cfg.enabled = True
        if hasattr(cfg, "shade_color"):
            cfg.shade_color = tuple(recipe["shadow_color"][:3])
        if hasattr(cfg, "parametric_rim_color"):
            cfg.parametric_rim_color = tuple(recipe["rim_color"][:3])
    mat.diffuse_color = tuple(recipe["base_color"][:4])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return driven
