# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shader graphs for Surface Effects. All values are scene-linear, with no external textures."""

from .scatter_nodes import _Tree


def _palette(t, factor, colors, name="Surface palette"):
    ramp = t.node("ShaderNodeValToRGB", {"Fac": factor}, label=name)
    ramp.name = name
    ramp.color_ramp.interpolation = "EASE"
    stops = ramp.color_ramp.elements
    for (position, color), stop in zip(colors[:2], stops):
        stop.position = position
        stop.color = (*color, 1.0)
    for position, color in colors[2:]:
        stop = stops.new(position)
        stop.color = (*color, 1.0)
    return t.out(ramp, "Color")


def _fur(t, preset, slot):
    # Vary colour along the comb direction. One sample per root keeps the tips brush-like.
    gradient = t.out(t.node("ShaderNodeAttribute", attribute_name=f"angelo_fur_tint_{slot}"), "Fac")
    normal = t.out(t.node("ShaderNodeAttribute", attribute_name=f"angelo_fur_normal_{slot}"), "Vector")
    t.next_column()
    normal = t.out(t.node("ShaderNodeVectorTransform", {"Vector": normal}, vector_type="NORMAL",
                          convert_from="OBJECT", convert_to="WORLD"))
    colors = ((0.24, (0.97, 0.43, 0.12)), (0.88, (0.83, 0.82, 1.0)), (0.62, (0.42, 0.28, 0.68)))
    if preset == "PLUSH":
        colors = ((0.05, (0.59, 0.50, 0.78)), (0.92, (1.0, 0.94, 0.99)))
    color = _palette(t, gradient, colors)
    # Blend back a little facet detail while keeping the lighting of the underlying smooth surface.
    t.next_column()
    face = t.out(t.node("ShaderNodeNewGeometry"), "Normal")
    t.next_column()
    mixed = t.out(t.node("ShaderNodeMixRGB", {"Fac": 0.07, "Color1": normal, "Color2": face}))
    t.next_column()
    return {"Base Color": color, "Normal": mixed, "Roughness": 0.86, "Specular IOR Level": 0.13,
            "Emission Color": color, "Emission Strength": 0.22}


def _finish(t, preset):
    coords = t.out(t.node("ShaderNodeTexCoord"), "Generated")
    facing = t.out(t.node("ShaderNodeLayerWeight"), "Facing")
    t.next_column()
    if preset == "HAMMERED":
        cells = t.node("ShaderNodeTexVoronoi", {"Vector": coords, "Scale": 19.0, "Smoothness": 0.36},
                       feature="SMOOTH_F1", label="Hammer marks")
        height = t.out(cells, "Distance")
        factor = height
        colors = ((0.0, (0.53, 0.18, 0.07)), (0.82, (0.99, 0.61, 0.23)))
        settings = {"Metallic": 1.0, "Roughness": 0.29, "Coat Weight": 0.18}
        strength, distance = 0.62, 0.022
    elif preset == "OPAL":
        height = t.out(t.node("ShaderNodeTexNoise", {"Vector": coords, "Scale": 5.5, "Detail": 4.0,
                                                     "Distortion": 1.1}), "Fac")
        t.next_column()
        factor = t.math("MULTIPLY_ADD", facing, 0.44, t.math("MULTIPLY", height, 0.70))
        colors = ((0.22, (0.06, 0.27, 0.57)), (0.82, (0.98, 0.39, 0.47)), (0.46, (0.11, 0.84, 0.72)),
                  (0.63, (0.62, 0.41, 0.94)))
        settings = {"Metallic": 0.22, "Roughness": 0.21, "Coat Weight": 0.74,
                    "Coat Roughness": 0.09, "Thin Film Thickness": 410.0, "Thin Film IOR": 1.42}
        strength, distance = 0.09, 0.002
    else:  # Velvet. Lift the nap at grazing angles, with fine grain in the normal.
        height = t.out(t.node("ShaderNodeTexNoise", {"Vector": coords, "Scale": 180.0, "Detail": 2.0}), "Fac")
        factor = facing
        colors = ((0.0, (0.070, 0.002, 0.018)), (1.0, (0.58, 0.042, 0.115)))
        settings = {"Roughness": 0.72, "Sheen Weight": 0.92, "Sheen Roughness": 0.46,
                    "Sheen Tint": (0.93, 0.32, 0.52, 1.0)}
        strength, distance = 0.27, 0.001
    t.next_column()
    height.node.name = "Surface texture"
    color = _palette(t, factor, colors)
    t.row += 1
    bump = t.node("ShaderNodeBump", {"Height": height, "Strength": strength, "Distance": distance})
    return {"Base Color": color, "Normal": t.out(bump), **settings}


def _cel_output(t, inputs):
    """Map EEVEE's Blender 5.3 per-light NPR lighting through an editable ramp. Cycles uses Principled."""
    t.row = 4
    le = t.node("ShaderNodeLightEvaluation", {"Normal": inputs["Normal"]}, mode="DIFFUSE")
    t.row += 1
    linfo = t.node("ShaderNodeLightInfo")
    t.row += 1
    sray = t.node("ShaderNodeShadowRaycast", {"Softness": 0.25})
    t.next_column()
    t.row = 4
    n_unit = t.out(t.node("ShaderNodeVectorMath", {"Vector": inputs["Normal"]}, operation="NORMALIZE"), "Vector")
    t.row += 1
    ndotl_node = t.node("ShaderNodeVectorMath", {0: n_unit, 1: t.out(le, "Direction")}, operation="DOT_PRODUCT")
    ndotl = t.out(ndotl_node, "Value")
    hl = t.math("MULTIPLY_ADD", ndotl, 0.5, 0.5)
    sh_bw = t.out(t.node("ShaderNodeRGBToBW", {"Color": t.out(sray, "Color")}), "Val")
    d2 = t.math("MAXIMUM", t.math("MULTIPLY", t.out(le, "Distance"), t.out(le, "Distance")), 0.25)
    w_node = t.node("ShaderNodeMath", {0: t.out(linfo, "Power"), 1: d2}, operation="DIVIDE", use_clamp=True)
    w = t.math("MULTIPLY", t.out(w_node, "Value"), t.out(le, "Mask"))
    t.next_column()
    t.row = 4
    lit_fac = t.math("MULTIPLY", hl, sh_bw)
    wash = _palette(t, lit_fac, ((0.12, (0.37, 0.35, 0.63)), (0.66, (1.45, 1.30, 1.28))), "Light and shadow")
    hemi = t.node("ShaderNodeMapRange", {"Value": ndotl, "From Min": -0.25, "From Max": 0.25,
                                         "To Min": 0.0, "To Max": 1.0}, clamp=True, interpolation_type="SMOOTHSTEP")
    t.next_column()
    t.row = 4
    lscale = t.math("MULTIPLY", w, t.out(hemi, "Result"))
    lscale_rgb = t.out(t.node("ShaderNodeCombineColor", {"Red": lscale, "Green": lscale, "Blue": lscale}), "Color")
    tinted = t.out(t.node("ShaderNodeMixRGB", {"Fac": 1.0, "Color1": wash, "Color2": lscale_rgb},
                          blend_type="MULTIPLY"))
    diff_light = t.out(t.node("ShaderNodeMixRGB", {"Fac": 1.0, "Color1": tinted, "Color2": t.out(linfo, "Color")},
                              blend_type="MULTIPLY"))
    t.next_column()
    t.row = 4
    acc = t.out(t.node("ShaderNodeLightAccumulation", {
        "Diffuse Light": diff_light,
        "Diffuse Color": inputs["Base Color"],
    }), "Shader")
    t.row += 1
    sh_tint = t.out(t.node("ShaderNodeMixRGB", {
        "Fac": 1.0, "Color1": inputs["Base Color"], "Color2": (0.28, 0.26, 0.48, 1.0),
    }, blend_type="MULTIPLY"))
    sh_emit = t.out(t.node("ShaderNodeEmission", {"Color": sh_tint, "Strength": 0.35}), "Emission")
    t.next_column()
    t.row = 4
    add_sh = t.node("ShaderNodeAddShader", {0: acc, 1: sh_emit})
    t.next_column()
    t.row = 4
    t.node("ShaderNodeOutputMaterial", {"Surface": t.out(add_sh, "Shader")}, target="EEVEE", is_active_output=True)


def shade(material, preset, slot):
    """Populate a fresh material. The modifier owns it, leaving the object's slot unchanged."""
    tree = material.node_tree
    tree.nodes.clear()
    t = _Tree(tree)
    inputs = _fur(t, preset, slot) if preset in {"SWEPT_FUR", "PLUSH"} else _finish(t, preset)
    t.next_column()
    bsdf = t.node("ShaderNodeBsdfPrincipled", inputs)
    bsdf.name = "Principled BSDF"
    t.next_column()
    output = t.node("ShaderNodeOutputMaterial", {"Surface": t.out(bsdf)})
    if preset in {"SWEPT_FUR", "PLUSH"}:
        output.target = "CYCLES"
        _cel_output(t, inputs)
    # The shared writer's compact spacing needs room for full colour ramps and texture nodes.
    for node in tree.nodes:
        node.location.x *= 1.35
        node.location.y *= 1.9
    material.diffuse_color = tree.nodes["Surface palette"].color_ramp.evaluate(0.5)
    material.metallic = inputs.get("Metallic", 0.0)
    material.roughness = inputs["Roughness"]
