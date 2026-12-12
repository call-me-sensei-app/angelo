# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 anime cel/toon and inverted-hull ink shader graph builders.

All shader graphs use 100% native Blender 5.3 nodes (no deprecated Material.use_nodes
writes when node_tree already exists) and render across Metal, Vulkan and OpenGL.
"""

import bpy

from . import material_display_sync
from .action_node_graphs import IMAGE_MARKER, configure_color_ramp
from .refusal_codes import RefusalError

STYLE_ENGINES = {
    'EEVEE_CEL': 'eevee_only',
    'CYCLES_TOON': 'eevee_and_cycles',
    'NPR_LIGHT': 'eevee_only',
}


def _ensure_node_tree(context, material):
    if material.node_tree is None:
        raise RefusalError('Material has no shader node tree', code='INTERNAL_ERROR')
    if context is not None and hasattr(context, 'owned_ids'):
        context.owned_ids.add(material.node_tree)
    return material.node_tree


def _by_id(sockets, identifier):
    return next(sock for sock in sockets if sock.identifier == identifier)


def _default_highlight(base_color):
    r, g, b, a = base_color
    return [min(1.0, r * 1.18 + 0.08), min(1.0, g * 1.16 + 0.07), min(1.0, b * 1.12 + 0.05), float(a)]


def _cel_ramp_stops(params, base_color, shadow_color, highlight_color):
    """Compute crisp 2-, 3-, or 4-band ColorRamp stops and interpolation mode."""
    bands = params['bands']
    s_thr = float(params['shadow_threshold'])
    s_soft = float(params['shadow_softness'])
    h_thr = float(params['highlight_threshold'])
    h_soft = float(params['highlight_softness'])
    hard = s_soft <= 1e-4 and (bands == 2 or h_soft <= 1e-4)
    mid_shadow = [0.5 * (s + b) for s, b in zip(shadow_color[:3], base_color[:3])] + [float(base_color[3])]
    m_thr = max(1e-4, min(max(1e-4, s_thr - 1e-4), 0.5 * s_thr))
    if hard:
        stops = [[0.0, shadow_color]]
        if bands >= 4:
            stops.append([m_thr, mid_shadow])
        stops.append([max(0.0, min(1.0, s_thr)), base_color])
        if bands >= 3:
            stops.append([max(min(1.0, s_thr + 1e-4), min(1.0, h_thr)), highlight_color])
        return 'CONSTANT', stops
    s_lo = max(0.0, s_thr - 0.5 * s_soft)
    s_hi = min(1.0, max(s_lo + 1e-4, s_thr + 0.5 * s_soft))
    if bands >= 4:
        m_lo = max(0.0, min(s_lo - 2e-4, m_thr - 0.5 * s_soft))
        m_hi = max(m_lo + 1e-4, min(s_lo - 1e-4, m_thr + 0.5 * s_soft))
        stops = [[m_lo, shadow_color], [m_hi, mid_shadow], [s_lo, mid_shadow], [s_hi, base_color]]
    else:
        stops = [[s_lo, shadow_color], [s_hi, base_color]]
    if bands >= 3:
        h_lo = min(1.0, max(s_hi + 1e-4, h_thr - 0.5 * h_soft))
        h_hi = min(1.0, max(h_lo + 1e-4, h_thr + 0.5 * h_soft))
        stops.extend([[h_lo, base_color], [h_hi, highlight_color]])
    return 'LINEAR', stops


def _rim_ramp_stops(threshold, softness):
    thr = float(threshold)
    soft = float(softness)
    if soft <= 1e-4:
        return 'CONSTANT', [[0.0, [0.0, 0.0, 0.0, 1.0]], [max(0.0, min(1.0, thr)), [1.0, 1.0, 1.0, 1.0]]]
    lo = max(0.0, thr - 0.5 * soft)
    hi = min(1.0, max(lo + 1e-4, thr + 0.5 * soft))
    return 'LINEAR', [[lo, [0.0, 0.0, 0.0, 1.0]], [hi, [1.0, 1.0, 1.0, 1.0]]]


def _add_texture_multiply(tree, color_socket, image_id, x, y):
    """Multiply a loaded image datablock (deferred via IMAGE_MARKER) into cel colors."""
    from .action_world import resolve_image
    resolve_image(image_id)  # Validate early so expired/missing image IDs fail closed.
    tex = tree.nodes.new('ShaderNodeTexImage')
    tex.name = tex.label = 'BaseTexture'
    tex.location = (x - 320, y - 260)
    tex[IMAGE_MARKER] = image_id
    mix = tree.nodes.new('ShaderNodeMix')
    mix.name = mix.label = 'TextureMultiply'
    mix.data_type = 'RGBA'
    mix.blend_type = 'MULTIPLY'
    mix.clamp_result = True
    _by_id(mix.inputs, 'Factor_Float').default_value = 1.0
    mix.location = (x, y)
    tree.links.new(color_socket, _by_id(mix.inputs, 'A_Color'))
    tree.links.new(tex.outputs['Color'], _by_id(mix.inputs, 'B_Color'))
    return _by_id(mix.outputs, 'Result_Color')


def _add_hair_specular_color(tree, color_socket, highlight_color, x, y):
    """Add stylized view-dependent anime angel-ring hair specular band to a color socket."""
    geom = tree.nodes.new('ShaderNodeNewGeometry')
    geom.name = geom.label = 'HairGeom'
    geom.location = (x - 900, y - 460)
    add_hv = tree.nodes.new('ShaderNodeVectorMath')
    add_hv.name = add_hv.label = 'HairHalfVec'
    add_hv.operation = 'ADD'
    add_hv.location = (x - 700, y - 460)
    norm_hv = tree.nodes.new('ShaderNodeVectorMath')
    norm_hv.name = norm_hv.label = 'HairHalfNorm'
    norm_hv.operation = 'NORMALIZE'
    norm_hv.location = (x - 520, y - 460)
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    sep.name = sep.label = 'HairHalfXYZ'
    sep.location = (x - 340, y - 460)
    abs_z = tree.nodes.new('ShaderNodeMath')
    abs_z.name = abs_z.label = 'HairRingZ'
    abs_z.operation = 'ABSOLUTE'
    abs_z.location = (x - 180, y - 460)
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    ramp.name = ramp.label = 'HairSpecularRamp'
    ramp.location = (x, y - 460)
    configure_color_ramp(ramp, 'LINEAR', 'RGB', [
        [0.0, [0.0, 0.0, 0.0, 1.0]],
        [0.34, [0.0, 0.0, 0.0, 1.0]],
        [0.38, [1.0, 1.0, 1.0, 1.0]],
        [0.52, [1.0, 1.0, 1.0, 1.0]],
        [0.56, [0.0, 0.0, 0.0, 1.0]],
    ])
    mix = tree.nodes.new('ShaderNodeMix')
    mix.name = mix.label = 'HairSpecularMix'
    mix.data_type = 'RGBA'
    mix.blend_type = 'MIX'
    mix.clamp_factor = True
    mix.location = (x + 280, y)
    scale_fac = tree.nodes.new('ShaderNodeMath')
    scale_fac.name = scale_fac.label = 'HairSpecStrength'
    scale_fac.operation = 'MULTIPLY'
    scale_fac.use_clamp = True
    scale_fac.inputs[1].default_value = 0.65
    scale_fac.location = (x + 120, y - 260)
    tree.links.new(geom.outputs['Normal'], add_hv.inputs[0])
    tree.links.new(geom.outputs['Incoming'], add_hv.inputs[1])
    tree.links.new(add_hv.outputs['Vector'], norm_hv.inputs[0])
    tree.links.new(norm_hv.outputs['Vector'], sep.inputs['Vector'])
    tree.links.new(sep.outputs['Z'], abs_z.inputs[0])
    tree.links.new(abs_z.outputs['Value'], ramp.inputs['Fac'])
    tree.links.new(ramp.outputs['Color'], scale_fac.inputs[0])
    tree.links.new(scale_fac.outputs['Value'], _by_id(mix.inputs, 'Factor_Float'))
    tree.links.new(color_socket, _by_id(mix.inputs, 'A_Color'))
    _by_id(mix.inputs, 'B_Color').default_value = highlight_color
    return _by_id(mix.outputs, 'Result_Color')


def _build_rim_mask(tree, params, x, y):
    lw = tree.nodes.new('ShaderNodeLayerWeight')
    lw.name = lw.label = 'RimLayerWeight'
    lw.inputs['Blend'].default_value = 0.5
    lw.location = (x - 420, y)
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    ramp.name = ramp.label = 'RimRamp'
    ramp.location = (x - 200, y)
    interp, stops = _rim_ramp_stops(params['rim_threshold'], params['rim_softness'])
    configure_color_ramp(ramp, interp, 'RGB', stops)
    mul = tree.nodes.new('ShaderNodeMath')
    mul.name = mul.label = 'RimStrength'
    mul.operation = 'MULTIPLY'
    mul.inputs[1].default_value = float(params['rim_strength'])
    mul.location = (x + 80, y)
    tree.links.new(lw.outputs['Facing'], ramp.inputs['Fac'])
    tree.links.new(ramp.outputs['Color'], mul.inputs[0])
    return mul.outputs['Value']


def _add_rim_color(tree, color_socket, params, rim_color, x, y):
    rim_mask = _build_rim_mask(tree, params, x - 120, y - 300)
    mix = tree.nodes.new('ShaderNodeMix')
    mix.name = mix.label = 'RimAdd'
    mix.data_type = 'RGBA'
    mix.blend_type = 'ADD'
    mix.clamp_factor = False
    mix.clamp_result = False
    mix.location = (x + 140, y)
    tree.links.new(rim_mask, _by_id(mix.inputs, 'Factor_Float'))
    tree.links.new(color_socket, _by_id(mix.inputs, 'A_Color'))
    _by_id(mix.inputs, 'B_Color').default_value = rim_color
    return _by_id(mix.outputs, 'Result_Color')


def _add_rim_shader(tree, shader_socket, params, rim_color, x, y):
    rim_mask = _build_rim_mask(tree, params, x - 180, y - 300)
    emit = tree.nodes.new('ShaderNodeEmission')
    emit.name = emit.label = 'RimEmission'
    emit.inputs['Color'].default_value = rim_color
    emit.location = (x + 40, y - 260)
    add = tree.nodes.new('ShaderNodeAddShader')
    add.name = add.label = 'RimAddShader'
    add.location = (x + 240, y)
    tree.links.new(rim_mask, emit.inputs['Strength'])
    tree.links.new(shader_socket, add.inputs[0])
    tree.links.new(emit.outputs['Emission'], add.inputs[1])
    return add.outputs['Shader']


def build_cel_shader(context, material, params):
    """Build an EEVEE_CEL, CYCLES_TOON or NPR_LIGHT anime material graph on ``material``."""
    tree = _ensure_node_tree(context, material)
    tree.nodes.clear()
    base_color = list(params['base_color'])
    shadow_color = list(params['shadow_color'])
    highlight_color = list(params['highlight_color']) if params['highlight_color'] is not None else _default_highlight(base_color)
    rim_color = list(params['rim_color']) if params['rim_color'] is not None else [1.0, 0.96, 0.92, 1.0]
    style = params['style']
    has_rim = float(params['rim_strength']) > 1e-6
    has_hair = bool(params['hair_specular'])
    texture_id = params['base_texture']

    out = tree.nodes.new('ShaderNodeOutputMaterial')
    out.name = out.label = 'Material Output'
    out.location = (900, 0)

    if style == 'EEVEE_CEL':
        diff = tree.nodes.new('ShaderNodeBsdfDiffuse')
        diff.name = diff.label = 'CelDiffuse'
        diff.inputs['Color'].default_value = (1.0, 1.0, 1.0, 1.0)
        diff.inputs['Roughness'].default_value = 0.0
        diff.location = (-600, 0)
        s2rgb = tree.nodes.new('ShaderNodeShaderToRGB')
        s2rgb.name = s2rgb.label = 'ShaderToRGB'
        s2rgb.location = (-380, 0)
        ramp = tree.nodes.new('ShaderNodeValToRGB')
        ramp.name = ramp.label = 'CelRamp'
        ramp.location = (-140, 0)
        interp, stops = _cel_ramp_stops(params, base_color, shadow_color, highlight_color)
        configure_color_ramp(ramp, interp, 'RGB', stops)
        tree.links.new(diff.outputs['BSDF'], s2rgb.inputs['Shader'])
        tree.links.new(s2rgb.outputs['Color'], ramp.inputs['Fac'])
        color_out = ramp.outputs['Color']
        if texture_id is not None:
            color_out = _add_texture_multiply(tree, color_out, texture_id, 180, 0)
        if has_hair:
            color_out = _add_hair_specular_color(tree, color_out, highlight_color, 340, 0)
        if has_rim:
            color_out = _add_rim_color(tree, color_out, params, rim_color, 540, 0)
        emit = tree.nodes.new('ShaderNodeEmission')
        emit.name = emit.label = 'CelEmission'
        emit.inputs['Strength'].default_value = 1.0
        emit.location = (700, 0)
        tree.links.new(color_out, emit.inputs['Color'])
        tree.links.new(emit.outputs['Emission'], out.inputs['Surface'])

    elif style == 'CYCLES_TOON':
        toon = tree.nodes.new('ShaderNodeBsdfToon')
        toon.name = toon.label = 'ToonDiffuse'
        toon.component = 'DIFFUSE'
        toon.inputs['Color'].default_value = base_color
        toon.inputs['Size'].default_value = max(0.05, min(1.0, 1.0 - float(params['shadow_threshold'])))
        toon.inputs['Smooth'].default_value = float(params['shadow_softness'])
        toon.location = (-160, 120)
        if texture_id is not None:
            from .action_world import resolve_image
            resolve_image(texture_id)
            tex = tree.nodes.new('ShaderNodeTexImage')
            tex.name = tex.label = 'BaseTexture'
            tex.location = (-640, 120)
            tex[IMAGE_MARKER] = texture_id
            mix = tree.nodes.new('ShaderNodeMix')
            mix.name = mix.label = 'TextureMultiply'
            mix.data_type = 'RGBA'
            mix.blend_type = 'MULTIPLY'
            mix.clamp_result = True
            _by_id(mix.inputs, 'Factor_Float').default_value = 1.0
            _by_id(mix.inputs, 'A_Color').default_value = base_color
            mix.location = (-380, 120)
            tree.links.new(tex.outputs['Color'], _by_id(mix.inputs, 'B_Color'))
            tree.links.new(_by_id(mix.outputs, 'Result_Color'), toon.inputs['Color'])
        shadow_fill = tree.nodes.new('ShaderNodeEmission')
        shadow_fill.name = shadow_fill.label = 'ShadowFill'
        shadow_fill.inputs['Color'].default_value = shadow_color
        shadow_fill.inputs['Strength'].default_value = 0.25
        shadow_fill.location = (-160, -140)
        shader_out = tree.nodes.new('ShaderNodeAddShader')
        shader_out.name = shader_out.label = 'ToonShadowAdd'
        shader_out.location = (120, 40)
        tree.links.new(toon.outputs['BSDF'], shader_out.inputs[0])
        tree.links.new(shadow_fill.outputs['Emission'], shader_out.inputs[1])
        cur = shader_out.outputs['Shader']
        if params['bands'] >= 3 or has_hair:
            gloss = tree.nodes.new('ShaderNodeBsdfToon')
            gloss.name = gloss.label = 'ToonGlossy'
            gloss.component = 'GLOSSY'
            gloss.inputs['Color'].default_value = highlight_color
            gloss.inputs['Size'].default_value = max(0.02, min(0.5, 1.0 - float(params['highlight_threshold'])))
            gloss.inputs['Smooth'].default_value = float(params['highlight_softness'])
            gloss.location = (120, -180)
            add_hl = tree.nodes.new('ShaderNodeAddShader')
            add_hl.name = add_hl.label = 'ToonHighlightAdd'
            add_hl.location = (360, 40)
            tree.links.new(cur, add_hl.inputs[0])
            tree.links.new(gloss.outputs['BSDF'], add_hl.inputs[1])
            cur = add_hl.outputs['Shader']
        if has_rim:
            cur = _add_rim_shader(tree, cur, params, rim_color, 520, 40)
        tree.links.new(cur, out.inputs['Surface'])

    else:  # NPR_LIGHT: Blender 5.3 per-light band mask * LightInfo * ShadowRaycast -> LightAccumulation
        le = tree.nodes.new('ShaderNodeLightEvaluation')
        le.name = le.label = 'LightEval'
        le.mode = 'DIFFUSE'
        le.location = (-840, 120)
        linfo = tree.nodes.new('ShaderNodeLightInfo')
        linfo.name = linfo.label = 'LightInfo'
        linfo.location = (-840, -140)
        sray = tree.nodes.new('ShaderNodeShadowRaycast')
        sray.name = sray.label = 'ShadowRaycast'
        sray.inputs['Softness'].default_value = 1.0
        sray.location = (-840, -340)
        ramp = tree.nodes.new('ShaderNodeValToRGB')
        ramp.name = ramp.label = 'CelRamp'
        ramp.location = (-560, 160)
        mid_band = [1.0, 1.0, 1.0, 1.0] if params['bands'] == 2 else [0.75, 0.75, 0.75, 1.0]
        interp, stops = _cel_ramp_stops(params, mid_band, [0.0, 0.0, 0.0, 1.0], [1.0, 1.0, 1.0, 1.0])
        configure_color_ramp(ramp, interp, 'RGB', stops)
        tree.links.new(le.outputs['Factor'], ramp.inputs['Fac'])

        band_mask = tree.nodes.new('ShaderNodeMath')
        band_mask.name = band_mask.label = 'BandMask'
        band_mask.operation = 'MULTIPLY'
        band_mask.location = (-280, 120)
        tree.links.new(ramp.outputs['Color'], band_mask.inputs[0])
        tree.links.new(le.outputs['Mask'], band_mask.inputs[1])

        power_clamp = tree.nodes.new('ShaderNodeMath')
        power_clamp.name = power_clamp.label = 'PowerClamp'
        power_clamp.operation = 'MINIMUM'
        power_clamp.use_clamp = True
        power_clamp.inputs[1].default_value = 1.0
        power_clamp.location = (-560, -140)
        tree.links.new(linfo.outputs['Power'], power_clamp.inputs[0])

        band_energy = tree.nodes.new('ShaderNodeMath')
        band_energy.name = band_energy.label = 'BandEnergy'
        band_energy.operation = 'MULTIPLY'
        band_energy.location = (-100, 80)
        tree.links.new(band_mask.outputs['Value'], band_energy.inputs[0])
        tree.links.new(power_clamp.outputs['Value'], band_energy.inputs[1])

        tint = tree.nodes.new('ShaderNodeMix')
        tint.name = tint.label = 'LightColorMul'
        tint.data_type = 'RGBA'
        tint.blend_type = 'MULTIPLY'
        tint.clamp_result = False
        _by_id(tint.inputs, 'Factor_Float').default_value = 1.0
        tint.location = (80, 80)
        tree.links.new(band_energy.outputs['Value'], _by_id(tint.inputs, 'A_Color'))
        tree.links.new(linfo.outputs['Color'], _by_id(tint.inputs, 'B_Color'))

        sh_mul = tree.nodes.new('ShaderNodeMix')
        sh_mul.name = sh_mul.label = 'ShadowMul'
        sh_mul.data_type = 'RGBA'
        sh_mul.blend_type = 'MULTIPLY'
        sh_mul.clamp_result = True
        _by_id(sh_mul.inputs, 'Factor_Float').default_value = 1.0
        sh_mul.location = (260, 80)
        tree.links.new(_by_id(tint.outputs, 'Result_Color'), _by_id(sh_mul.inputs, 'A_Color'))
        tree.links.new(sray.outputs['Color'], _by_id(sh_mul.inputs, 'B_Color'))

        acc = tree.nodes.new('ShaderNodeLightAccumulation')
        acc.name = acc.label = 'LightAccum'
        acc.location = (480, 40)
        tree.links.new(_by_id(sh_mul.outputs, 'Result_Color'), acc.inputs['Diffuse Light'])
        if texture_id is not None or has_hair:
            base_rgb = tree.nodes.new('ShaderNodeRGB')
            base_rgb.name = base_rgb.label = 'BaseColor'
            base_rgb.outputs[0].default_value = tuple(base_color)
            base_rgb.location = (-260, -340)
            diff_col = base_rgb.outputs[0]
            if texture_id is not None:
                diff_col = _add_texture_multiply(tree, diff_col, texture_id, 40, -340)
            if has_hair:
                diff_col = _add_hair_specular_color(tree, diff_col, highlight_color, 240, -340)
            tree.links.new(diff_col, acc.inputs['Diffuse Color'])
        else:
            acc.inputs['Diffuse Color'].default_value = tuple(base_color)

        shadow_fill = tree.nodes.new('ShaderNodeEmission')
        shadow_fill.name = shadow_fill.label = 'ShadowFill'
        shadow_fill.inputs['Color'].default_value = tuple(shadow_color)
        shadow_fill.inputs['Strength'].default_value = 0.25
        shadow_fill.location = (480, -200)
        add_shadow = tree.nodes.new('ShaderNodeAddShader')
        add_shadow.name = add_shadow.label = 'NprShadowAdd'
        add_shadow.location = (680, 0)
        tree.links.new(acc.outputs['Shader'], add_shadow.inputs[0])
        tree.links.new(shadow_fill.outputs['Emission'], add_shadow.inputs[1])
        cur = add_shadow.outputs['Shader']
        if has_rim:
            cur = _add_rim_shader(tree, cur, params, rim_color, 800, 0)
        tree.links.new(cur, out.inputs['Surface'])

    material_display_sync.sync(material, material_display_sync.CREATED)
    return len(tree.nodes), len(tree.links)


def build_ink_outline_material(context, name, color):
    """Create a backface-culled, shadowless pure-ink Emission material for EEVEE and Cycles."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    mat.use_backface_culling = True
    if hasattr(mat, 'use_backface_culling_shadow'):
        mat.use_backface_culling_shadow = True
    if hasattr(mat, 'use_transparent_shadow'):
        mat.use_transparent_shadow = True

    lp = tree.nodes.new('ShaderNodeLightPath')
    lp.name = lp.label = 'InkLightPath'
    lp.location = (-520, 220)
    geom = tree.nodes.new('ShaderNodeNewGeometry')
    geom.name = geom.label = 'InkGeometry'
    geom.location = (-520, 20)
    mask = tree.nodes.new('ShaderNodeMath')
    mask.name = mask.label = 'InkTransparentMask'
    mask.operation = 'MAXIMUM'
    mask.use_clamp = True
    mask.location = (-240, 140)
    emit = tree.nodes.new('ShaderNodeEmission')
    emit.name = emit.label = 'InkEmission'
    emit.inputs['Color'].default_value = tuple(color)
    emit.inputs['Strength'].default_value = 1.0
    emit.location = (-240, -60)
    transp = tree.nodes.new('ShaderNodeBsdfTransparent')
    transp.name = transp.label = 'InkShadowTransparent'
    transp.inputs['Color'].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (-240, -240)
    mix = tree.nodes.new('ShaderNodeMixShader')
    mix.name = mix.label = 'InkShadowBypass'
    mix.location = (60, 0)
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    out.name = out.label = 'Material Output'
    out.location = (300, 0)

    tree.links.new(lp.outputs['Is Shadow Ray'], mask.inputs[0])
    tree.links.new(geom.outputs['Backfacing'], mask.inputs[1])
    tree.links.new(mask.outputs['Value'], mix.inputs['Fac'])
    tree.links.new(emit.outputs['Emission'], mix.inputs[1])
    tree.links.new(transp.outputs['BSDF'], mix.inputs[2])
    tree.links.new(mix.outputs['Shader'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat
