# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender Hair Curves / Hair Cards material shaders and GPU Geometry Nodes child-strand modifier builders."""

import bpy


def _material_image_and_base_color(mat):
    """Return ``(image_or_None, (r, g, b))`` from a Blender material's node tree or diffuse color."""
    if mat is None:
        return None, (0.5, 0.5, 0.5)
    base_rgb = tuple(float(c) for c in mat.diffuse_color[:3])
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        return None, base_rgb

    img = None
    bsdf = next((n for n in nt.nodes if n.type in {"BSDF_PRINCIPLED", "BSDF_DIFFUSE", "EMISSION"}), None)
    if bsdf is not None:
        bc_sock = bsdf.inputs.get("Base Color") or bsdf.inputs.get("Color")
        if bc_sock is not None:
            if bc_sock.is_linked:
                seen = set()
                stack = [bc_sock.links[0].from_node]
                while stack and len(seen) < 12:
                    node = stack.pop()
                    if node in seen:
                        continue
                    seen.add(node)
                    if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
                        img = node.image
                        break
                    for inp in node.inputs:
                        if inp.is_linked:
                            stack.append(inp.links[0].from_node)
            elif hasattr(bc_sock, "default_value") and len(bc_sock.default_value) >= 3:
                base_rgb = tuple(float(c) for c in bc_sock.default_value[:3])
    if img is None:
        tex_node = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and getattr(n, "image", None) is not None), None)
        if tex_node is not None:
            img = tex_node.image
    return img, base_rgb


def _build_hair_curves_material(name, shader_mode, base_color, use_strand_color=True):
    """Create a production Principled Hair BSDF (Huang or Chiang) shader wired to linear strand_color."""
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (580, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.location = (260, 0)
    bsdf.model = "CHIANG" if shader_mode == "PRINCIPLED_HAIR_CHIANG" else "HUANG"
    bsdf.parametrization = "COLOR"

    for sname, val in (
        ("Roughness", 0.25),
        ("Radial Roughness", 0.36),
        ("Coat", 0.25),
        ("IOR", 1.55),
        ("Offset", 0.035),
        ("Random Color", 0.08),
        ("Random Roughness", 0.20),
    ):
        if sname in bsdf.inputs:
            bsdf.inputs[sname].default_value = val

    h_info = nt.nodes.new("ShaderNodeHairInfo")
    h_info.location = (-480, -140)
    if "Random" in bsdf.inputs:
        nt.links.new(h_info.outputs["Random"], bsdf.inputs["Random"])

    # Natural root-to-tip depth: richer darker roots (scalp AO) -> luminous mid-length & tips.
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-240, -160)
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.48, 0.45, 0.43, 1.0)
    ramp.color_ramp.elements[1].position = 0.72
    ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    nt.links.new(h_info.outputs["Intercept"], ramp.inputs["Fac"])

    mul = nt.nodes.new("ShaderNodeMix")
    mul.data_type = "RGBA"
    mul.blend_type = "MULTIPLY"
    mul.location = (20, 40)
    mul.inputs["Factor"].default_value = 1.0

    if use_strand_color:
        attr = nt.nodes.new("ShaderNodeAttribute")
        attr.attribute_name = "strand_color"
        attr.location = (-240, 120)
        nt.links.new(attr.outputs["Color"], mul.inputs[6])  # A (RGBA)
    else:
        bc = tuple(float(c) for c in base_color[:3])
        mul.inputs[6].default_value = (bc[0], bc[1], bc[2], 1.0)

    nt.links.new(ramp.outputs["Color"], mul.inputs[7])  # B (RGBA)
    nt.links.new(mul.outputs[2], bsdf.inputs["Color"])  # Result (RGBA)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _build_hair_cards_material(name, base_color):
    """Create a feathered multi-strand anisotropic material for game-engine HAIR_CARDS."""
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (740, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (420, 0)

    for sname, val in (
        ("Roughness", 0.52),
        ("Specular IOR Level", 0.34),
        ("Anisotropic", 0.65),
        ("Anisotropic Rotation", 0.25),
        ("Coat Weight", 0.0),
    ):
        if sname in bsdf.inputs:
            bsdf.inputs[sname].default_value = val

    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "strand_color"
    attr.location = (-260, 220)

    uv = nt.nodes.new("ShaderNodeTexCoord")
    uv.location = (-760, -140)
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-560, -140)
    nt.links.new(uv.outputs["UV"], sep.inputs["Vector"])

    # High-frequency longitudinal hair strand streaks along U for fibrous breakup & specular variation.
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.location = (-560, -360)
    mapping.inputs["Scale"].default_value = (30.0, 1.3, 1.0)
    nt.links.new(uv.outputs["UV"], mapping.inputs["Vector"])

    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-340, -360)
    noise.inputs["Scale"].default_value = 4.2
    noise.inputs["Detail"].default_value = 5.0
    noise.inputs["Roughness"].default_value = 0.6
    nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    # Subtle fiber-level albedo modulation (darker roots/grooves, warmer strand highlights).
    shade_map = nt.nodes.new("ShaderNodeMapRange")
    shade_map.location = (-100, 120)
    shade_map.clamp = True
    shade_map.inputs["From Min"].default_value = 0.25
    shade_map.inputs["From Max"].default_value = 0.80
    shade_map.inputs["To Min"].default_value = 0.72
    shade_map.inputs["To Max"].default_value = 1.18
    nt.links.new(noise.outputs["Fac"], shade_map.inputs["Value"])

    col_mix = nt.nodes.new("ShaderNodeMix")
    col_mix.data_type = "RGBA"
    col_mix.blend_type = "MULTIPLY"
    col_mix.location = (140, 200)
    col_mix.inputs["Factor"].default_value = 1.0
    rgba_a = next(s for s in col_mix.inputs if s.name == "A" and s.type == "RGBA")
    rgba_b = next(s for s in col_mix.inputs if s.name == "B" and s.type == "RGBA")
    rgba_out = next(s for s in col_mix.outputs if s.name == "Result" and s.type == "RGBA")
    nt.links.new(attr.outputs["Color"], rgba_a)
    nt.links.new(shade_map.outputs["Result"], rgba_b)
    nt.links.new(rgba_out, bsdf.inputs["Base Color"])

    # Micro strand bump breaks up flat quad specular into realistic silk hair fibers.
    bump = nt.nodes.new("ShaderNodeBump")
    bump.location = (180, -40)
    bump.inputs["Strength"].default_value = 0.22
    bump.inputs["Distance"].default_value = 0.0025
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    if "Normal" in bsdf.inputs:
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Horizontal edge fade across U (0.5 center -> 0/1 wispy side edges).
    sub = nt.nodes.new("ShaderNodeMath")
    sub.operation = "SUBTRACT"
    sub.location = (-340, -60)
    sub.inputs[1].default_value = 0.5
    nt.links.new(sep.outputs["X"], sub.inputs[0])

    abs_u = nt.nodes.new("ShaderNodeMath")
    abs_u.operation = "ABSOLUTE"
    abs_u.location = (-180, -60)
    nt.links.new(sub.outputs["Value"], abs_u.inputs[0])

    edge_fade = nt.nodes.new("ShaderNodeMapRange")
    edge_fade.location = (-20, -60)
    edge_fade.clamp = True
    edge_fade.inputs["From Min"].default_value = 0.14
    edge_fade.inputs["From Max"].default_value = 0.49
    edge_fade.inputs["To Min"].default_value = 1.0
    edge_fade.inputs["To Max"].default_value = 0.0
    nt.links.new(abs_u.outputs["Value"], edge_fade.inputs["Value"])

    # Root feather (V in [0.0, 0.08]) eliminates blocky square quad roots on the scalp.
    root_fade = nt.nodes.new("ShaderNodeMapRange")
    root_fade.location = (-20, -220)
    root_fade.clamp = True
    root_fade.inputs["From Min"].default_value = 0.0
    root_fade.inputs["From Max"].default_value = 0.08
    root_fade.inputs["To Min"].default_value = 0.18
    root_fade.inputs["To Max"].default_value = 1.0
    nt.links.new(sep.outputs["Y"], root_fade.inputs["Value"])

    # Tip feather along V (wispy tapered ends for V in [0.70, 1.0]).
    tip_fade = nt.nodes.new("ShaderNodeMapRange")
    tip_fade.location = (-20, -380)
    tip_fade.clamp = True
    tip_fade.inputs["From Min"].default_value = 0.68
    tip_fade.inputs["From Max"].default_value = 1.0
    tip_fade.inputs["To Min"].default_value = 1.0
    tip_fade.inputs["To Max"].default_value = 0.0
    nt.links.new(sep.outputs["Y"], tip_fade.inputs["Value"])

    v_mul = nt.nodes.new("ShaderNodeMath")
    v_mul.operation = "MULTIPLY"
    v_mul.use_clamp = True
    v_mul.location = (130, -280)
    nt.links.new(root_fade.outputs["Result"], v_mul.inputs[0])
    nt.links.new(tip_fade.outputs["Result"], v_mul.inputs[1])

    u_v_mul = nt.nodes.new("ShaderNodeMath")
    u_v_mul.operation = "MULTIPLY"
    u_v_mul.use_clamp = True
    u_v_mul.location = (180, -160)
    nt.links.new(edge_fade.outputs["Result"], u_v_mul.inputs[0])
    nt.links.new(v_mul.outputs["Value"], u_v_mul.inputs[1])

    alpha_mul = nt.nodes.new("ShaderNodeMath")
    alpha_mul.operation = "MULTIPLY"
    alpha_mul.use_clamp = True
    alpha_mul.location = (220, -360)
    nt.links.new(u_v_mul.outputs["Value"], alpha_mul.inputs[0])
    nt.links.new(noise.outputs["Fac"], alpha_mul.inputs[1])

    alpha_ramp = nt.nodes.new("ShaderNodeValToRGB")
    alpha_ramp.location = (80, -540)
    alpha_ramp.color_ramp.elements[0].position = 0.22
    alpha_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    alpha_ramp.color_ramp.elements[1].position = 0.56
    alpha_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    nt.links.new(alpha_mul.outputs["Value"], alpha_ramp.inputs["Fac"])

    nt.links.new(alpha_ramp.outputs["Color"], bsdf.inputs["Alpha"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def attach_hair_curves_children_geonodes(hair_obj, child_multiplier=12, spread_radius=0.006,
                                         strand_radius=0.0016, cranial_center=(0.0, 0.0, 0.22),
                                         seed=19):
    """Attach a Catmull-Rom GPU Geometry Nodes child-strand & clump modifier onto a CURVES object.

    Uses tight root anchoring + subtle outward cranial lift + coherent 3D wave noise so child
    strands never sink into the skull and render as silky, organic clumped hair.
    """
    mult = max(1, min(64, int(child_multiplier)))
    ng = bpy.data.node_groups.new(f"Angelo_MeshHairChildren_{hair_obj.name[:16]}", "GeometryNodeTree")
    ng["angelo_mesh_hair_children_v1"] = 1
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")

    # 1. Convert guide splines to smooth Catmull-Rom and resample for zero faceting.
    set_st = ng.nodes.new("GeometryNodeCurveSplineType")
    set_st.spline_type = "CATMULL_ROM"
    ng.links.new(n_in.outputs["Geometry"], set_st.inputs["Curve"])

    resamp = ng.nodes.new("GeometryNodeResampleCurve")
    if "Mode" in resamp.inputs:
        resamp.inputs["Mode"].default_value = "Count"
    resamp.inputs["Count"].default_value = 20
    ng.links.new(set_st.outputs["Curve"], resamp.inputs["Curve"])

    spl_param = ng.nodes.new("GeometryNodeSplineParameter")

    if mult > 1:
        # Duplicate each guide spline ``mult - 1`` times so total strands = guides * mult.
        dup = ng.nodes.new("GeometryNodeDuplicateElements")
        dup.domain = "SPLINE"
        dup.inputs["Amount"].default_value = mult - 1
        ng.links.new(resamp.outputs["Curve"], dup.inputs["Geometry"])

        idx_node = ng.nodes.new("GeometryNodeInputIndex")
        id_mix = ng.nodes.new("ShaderNodeMath")
        id_mix.operation = "MULTIPLY_ADD"
        id_mix.inputs[1].default_value = 97.0
        ng.links.new(idx_node.outputs["Index"], id_mix.inputs[0])
        ng.links.new(dup.outputs["Duplicate Index"], id_mix.inputs[2])

        rnd = ng.nodes.new("FunctionNodeRandomValue")
        rnd.data_type = "FLOAT_VECTOR"
        r = float(max(0.0005, spread_radius))
        rnd.inputs["Min"].default_value = (-r, -r, -r)
        rnd.inputs["Max"].default_value = (r, r, r)
        rnd.inputs["Seed"].default_value = int(seed)
        ng.links.new(id_mix.outputs["Value"], rnd.inputs["ID"])

        cap = ng.nodes.new("GeometryNodeCaptureAttribute")
        cap.domain = "CURVE"
        cap.capture_items.new("VECTOR", name="child_offset")
        ng.links.new(dup.outputs["Geometry"], cap.inputs["Geometry"])
        ng.links.new(rnd.outputs["Value"], cap.inputs["child_offset"])

        # Project child offset onto the evaluated scalp tangent plane: prefer curve-domain
        # ``surface_normal`` (which follows animated/skinned heads without swimming!) and fall
        # back to radial ``normalize(P - cranial_center)`` only when ``surface_normal`` is absent.
        pos_in = ng.nodes.new("GeometryNodeInputPosition")
        sub_c = ng.nodes.new("ShaderNodeVectorMath")
        sub_c.operation = "SUBTRACT"
        sub_c.inputs[1].default_value = tuple(float(v) for v in cranial_center[:3])
        ng.links.new(pos_in.outputs["Position"], sub_c.inputs[0])

        nrm_fallback = ng.nodes.new("ShaderNodeVectorMath")
        nrm_fallback.operation = "NORMALIZE"
        ng.links.new(sub_c.outputs["Vector"], nrm_fallback.inputs[0])

        surf_nrm_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
        surf_nrm_attr.data_type = "FLOAT_VECTOR"
        surf_nrm_attr.inputs["Name"].default_value = "surface_normal"

        surf_nrm_len = ng.nodes.new("ShaderNodeVectorMath")
        surf_nrm_len.operation = "LENGTH"
        ng.links.new(surf_nrm_attr.outputs["Attribute"], surf_nrm_len.inputs[0])

        has_surf_nrm = ng.nodes.new("FunctionNodeCompare")
        has_surf_nrm.data_type = "FLOAT"
        has_surf_nrm.operation = "GREATER_THAN"
        has_surf_nrm.inputs["B"].default_value = 1e-4
        ng.links.new(surf_nrm_len.outputs["Value"], has_surf_nrm.inputs["A"])

        surf_nrm_unit = ng.nodes.new("ShaderNodeVectorMath")
        surf_nrm_unit.operation = "NORMALIZE"
        ng.links.new(surf_nrm_attr.outputs["Attribute"], surf_nrm_unit.inputs[0])

        nrm_switch = ng.nodes.new("GeometryNodeSwitch")
        nrm_switch.input_type = "VECTOR"
        ng.links.new(has_surf_nrm.outputs["Result"], nrm_switch.inputs["Switch"])
        ng.links.new(nrm_fallback.outputs["Vector"], nrm_switch.inputs["False"])
        ng.links.new(surf_nrm_unit.outputs["Vector"], nrm_switch.inputs["True"])

        # rnd_rad = dot(rnd, nrm_c); rnd_tang = rnd - rnd_rad * nrm_c
        dot_rn = ng.nodes.new("ShaderNodeVectorMath")
        dot_rn.operation = "DOT_PRODUCT"
        ng.links.new(cap.outputs["child_offset"], dot_rn.inputs[0])
        ng.links.new(nrm_switch.outputs["Output"], dot_rn.inputs[1])

        rad_vec = ng.nodes.new("ShaderNodeVectorMath")
        rad_vec.operation = "SCALE"
        ng.links.new(nrm_switch.outputs["Output"], rad_vec.inputs[0])
        ng.links.new(dot_rn.outputs["Value"], rad_vec.inputs["Scale"])

        tang_off = ng.nodes.new("ShaderNodeVectorMath")
        tang_off.operation = "SUBTRACT"
        ng.links.new(cap.outputs["child_offset"], tang_off.inputs[0])
        ng.links.new(rad_vec.outputs["Vector"], tang_off.inputs[1])

        # Tangential scalp-fill envelope: full cell-radius fan at roots (1.0 -> seamless scalp coverage!)
        # tapering gently down to 0.72 mid-shaft -> 0.38 feathered clumped tips!
        env_ramp = ng.nodes.new("ShaderNodeFloatCurve")
        pts = env_ramp.mapping.curves[0].points
        pts[0].location = (0.0, 1.00)
        pts[1].location = (1.0, 0.38)
        pts.new(0.45, 0.72)
        env_ramp.mapping.update()
        ng.links.new(spl_param.outputs["Factor"], env_ramp.inputs["Value"])

        v_sc = ng.nodes.new("ShaderNodeVectorMath")
        v_sc.operation = "SCALE"
        ng.links.new(tang_off.outputs["Vector"], v_sc.inputs[0])
        ng.links.new(env_ramp.outputs["Value"], v_sc.inputs["Scale"])

        # Non-negative outward volume loft keeps every child strand cleanly outside the skull/bust!
        abs_rad = ng.nodes.new("ShaderNodeMath")
        abs_rad.operation = "ABSOLUTE"
        ng.links.new(dot_rn.outputs["Value"], abs_rad.inputs[0])

        loft_scale = ng.nodes.new("ShaderNodeMath")
        loft_scale.operation = "MULTIPLY"
        loft_scale.inputs[1].default_value = 0.45
        ng.links.new(abs_rad.outputs["Value"], loft_scale.inputs[0])

        loft_mul = ng.nodes.new("ShaderNodeMath")
        loft_mul.operation = "MULTIPLY"
        ng.links.new(loft_scale.outputs["Value"], loft_mul.inputs[0])
        ng.links.new(spl_param.outputs["Factor"], loft_mul.inputs[1])

        loft_vec = ng.nodes.new("ShaderNodeVectorMath")
        loft_vec.operation = "SCALE"
        ng.links.new(nrm_switch.outputs["Output"], loft_vec.inputs[0])
        ng.links.new(loft_mul.outputs["Value"], loft_vec.inputs["Scale"])

        tot_off = ng.nodes.new("ShaderNodeVectorMath")
        tot_off.operation = "ADD"
        ng.links.new(v_sc.outputs["Vector"], tot_off.inputs[0])
        ng.links.new(loft_vec.outputs["Vector"], tot_off.inputs[1])

        set_p = ng.nodes.new("GeometryNodeSetPosition")
        ng.links.new(cap.outputs["Geometry"], set_p.inputs["Geometry"])
        ng.links.new(tot_off.outputs["Vector"], set_p.inputs["Offset"])

        join = ng.nodes.new("GeometryNodeJoinGeometry")
        ng.links.new(resamp.outputs["Curve"], join.inputs["Geometry"])
        ng.links.new(set_p.outputs["Geometry"], join.inputs["Geometry"])
        geo_out = join.outputs["Geometry"]
    else:
        geo_out = resamp.outputs["Curve"]

    # Root-to-tip physical strand radius taper (full root -> silky fine tip).
    rad_map = ng.nodes.new("ShaderNodeMapRange")
    rad_map.clamp = True
    rad_map.inputs["From Min"].default_value = 0.0
    rad_map.inputs["From Max"].default_value = 1.0
    rad_map.inputs["To Min"].default_value = float(strand_radius)
    rad_map.inputs["To Max"].default_value = float(strand_radius) * 0.14
    ng.links.new(spl_param.outputs["Factor"], rad_map.inputs["Value"])

    set_r = ng.nodes.new("GeometryNodeSetCurveRadius")
    ng.links.new(geo_out, set_r.inputs["Curve"])
    ng.links.new(rad_map.outputs["Result"], set_r.inputs["Radius"])

    ng.links.new(set_r.outputs["Curve"], n_out.inputs["Geometry"])

    mod = hair_obj.modifiers.get("Angelo_MeshHair_Children") or hair_obj.modifiers.new("Angelo_MeshHair_Children", "NODES")
    mod.node_group = ng
    return mod
