# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 anime cel/toon and inverted-hull ink shader graph builders.

All shader graphs use 100% native Blender 5.3 nodes (no deprecated Material.use_nodes
writes when node_tree already exists) and render across Metal, Vulkan and OpenGL.
"""

import bpy

from . import material_display_sync
from .action_node_graphs import IMAGE_MARKER, configure_color_ramp
from .anime_npr_shader_group import (
    NPR_GROUP_NAME,
    default_terminator_linear,
    instantiate_npr_group,
    wire_dual_outputs,
    wire_smooth_rim_normal,
)
from .refusal_codes import RefusalError

STYLE_ENGINES = {
    'EEVEE_CEL': 'eevee_only',
    'CYCLES_TOON': 'eevee_and_cycles',
    'NPR_LIGHT': 'eevee_and_cycles',
    'TOUMEIKAN': 'eevee_and_cycles',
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


def _build_rim_mask(tree, params, x, y, *, ridge_guard=0.0, use_smooth_rim_attr=False):
    geom = None
    if use_smooth_rim_attr:
        from .action_anime_helpers import build_smooth_rim_facing
        geom, facing_sock, eff_n_sock = build_smooth_rim_facing(tree, x, y, _by_id)
    else:
        lw = tree.nodes.new('ShaderNodeLayerWeight')
        lw.name = lw.label = 'RimLayerWeight'
        lw.inputs['Blend'].default_value = 0.5
        lw.location = (x - 420, y)
        facing_sock, eff_n_sock = lw.outputs['Facing'], None
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    ramp.name = ramp.label = 'RimRamp'
    ramp.location = (x - 160, y)
    interp, stops = _rim_ramp_stops(params['rim_threshold'], params['rim_softness'])
    configure_color_ramp(ramp, interp, 'RGB', stops)
    mul = tree.nodes.new('ShaderNodeMath')
    mul.name = mul.label = 'RimStrength'
    mul.operation = 'MULTIPLY'
    mul.inputs[1].default_value = float(params['rim_strength'])
    mul.location = (x + 80, y)
    tree.links.new(facing_sock, ramp.inputs['Fac'])
    tree.links.new(ramp.outputs['Color'], mul.inputs[0])
    out_sock = mul.outputs['Value']
    if float(ridge_guard) > 1e-4:
        if geom is None:
            geom = tree.nodes.new('ShaderNodeNewGeometry')
            geom.location = (x - 420, y - 200)
        dot_nt = tree.nodes.new('ShaderNodeVectorMath')
        dot_nt.operation, dot_nt.location = 'DOT_PRODUCT', (x - 240, y - 200)
        tree.links.new(eff_n_sock if eff_n_sock is not None else geom.outputs['Normal'], dot_nt.inputs[0])
        tree.links.new(geom.outputs['True Normal'], dot_nt.inputs[1])
        mr = tree.nodes.new('ShaderNodeMapRange')
        mr.clamp, mr.interpolation_type, mr.location = True, 'SMOOTHSTEP', (x - 60, y - 200)
        mr.inputs['From Min'].default_value, mr.inputs['From Max'].default_value = 0.25, 0.78
        mr.inputs['To Min'].default_value, mr.inputs['To Max'].default_value = max(0.20, 1.0 - 0.80 * float(ridge_guard)), 1.0
        tree.links.new(dot_nt.outputs['Value'], mr.inputs['Value'])
        rg_mul = tree.nodes.new('ShaderNodeMath')
        rg_mul.operation, rg_mul.location = 'MULTIPLY', (x + 220, y)
        tree.links.new(out_sock, rg_mul.inputs[0])
        tree.links.new(mr.outputs['Result'], rg_mul.inputs[1])
        out_sock = rg_mul.outputs['Value']
    return out_sock


def _add_rim_color(tree, color_socket, params, rim_color, x, y, *, ridge_guard=0.0):
    rim_mask = _build_rim_mask(tree, params, x - 120, y - 300, ridge_guard=ridge_guard)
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


def _add_rim_shader(tree, shader_socket, params, rim_color, x, y, *, ridge_guard=0.0, use_smooth_rim_attr=False):
    rim_mask = _build_rim_mask(tree, params, x - 180, y - 300, ridge_guard=ridge_guard, use_smooth_rim_attr=use_smooth_rim_attr)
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


def _build_cycles_toon_branch(tree, params, base_color, shadow_color, highlight_color, rim_color,
                              *, has_rim, has_hair, texture_id, y_offset=0, reuse_tex=None,
                              is_toumeikan=False, ridge_guard=0.0, backlit_color=None, backlit_strength=0.0,
                              use_smooth_rim_attr=False):
    """Build energy-conserving Cycles-compatible Toon BSDF + ShadowFill (+ glossy/backlit/rim) shader branch."""
    sh_emit = 0.68 if is_toumeikan else 0.55
    delta_col = (
        max(0.015, min(1.0, base_color[0] - shadow_color[0] * sh_emit)),
        max(0.015, min(1.0, base_color[1] - shadow_color[1] * sh_emit)),
        max(0.015, min(1.0, base_color[2] - shadow_color[2] * sh_emit)),
        float(base_color[3]),
    )
    toon = tree.nodes.new('ShaderNodeBsdfToon')
    toon.name = toon.label = 'ToonDiffuse'
    toon.component = 'DIFFUSE'
    toon.inputs['Color'].default_value = delta_col
    toon.inputs['Size'].default_value = max(0.05, min(1.0, 1.0 - float(params['shadow_threshold'])))
    toon.inputs['Smooth'].default_value = (
        max(0.18, float(params['shadow_softness'])) if is_toumeikan else float(params['shadow_softness'])
    )
    toon.location = (-160, 120 + y_offset)
    if texture_id is not None:
        tex = reuse_tex
        if tex is None:
            from .action_world import resolve_image
            resolve_image(texture_id)
            tex = tree.nodes.new('ShaderNodeTexImage')
            tex.name = tex.label = 'BaseTexture'
            tex.location = (-640, 120 + y_offset)
            tex[IMAGE_MARKER] = texture_id
        mix = tree.nodes.new('ShaderNodeMix')
        mix.name = mix.label = 'TextureMultiply' if reuse_tex is None else 'CyclesTextureMultiply'
        mix.data_type = 'RGBA'
        mix.blend_type = 'MULTIPLY'
        mix.clamp_result = True
        _by_id(mix.inputs, 'Factor_Float').default_value = 1.0
        _by_id(mix.inputs, 'A_Color').default_value = delta_col
        mix.location = (-380, 120 + y_offset)
        tree.links.new(tex.outputs['Color'], _by_id(mix.inputs, 'B_Color'))
        tree.links.new(_by_id(mix.outputs, 'Result_Color'), toon.inputs['Color'])
    shadow_fill = tree.nodes.new('ShaderNodeEmission')
    shadow_fill.name = shadow_fill.label = 'ShadowFill'
    shadow_fill.inputs['Color'].default_value = shadow_color
    shadow_fill.inputs['Strength'].default_value = sh_emit
    shadow_fill.location = (-160, -140 + y_offset)
    shader_out = tree.nodes.new('ShaderNodeAddShader')
    shader_out.name = shader_out.label = 'ToonShadowAdd'
    shader_out.location = (120, 40 + y_offset)
    tree.links.new(toon.outputs['BSDF'], shader_out.inputs[0])
    tree.links.new(shadow_fill.outputs['Emission'], shader_out.inputs[1])
    cur = shader_out.outputs['Shader']
    if float(backlit_strength) > 1e-4:
        bcol = backlit_color or [
            min(1.0, base_color[0] * 0.45 + 0.55),
            min(1.0, base_color[1] * 0.42 + 0.52),
            min(1.0, base_color[2] * 0.48 + 0.55),
            1.0,
        ]
        b_scale = min(0.65, float(backlit_strength) * 0.45)
        transl = tree.nodes.new('ShaderNodeBsdfTranslucent')
        transl.name = transl.label = 'BacklitTranslucent'
        transl.inputs['Color'].default_value = (
            min(1.0, bcol[0] * b_scale), min(1.0, bcol[1] * b_scale), min(1.0, bcol[2] * b_scale), 1.0,
        )
        transl.location = (120, -340 + y_offset)
        add_bl = tree.nodes.new('ShaderNodeAddShader')
        add_bl.name = add_bl.label = 'BacklitAdd'
        add_bl.location = (320, -40 + y_offset)
        tree.links.new(cur, add_bl.inputs[0])
        tree.links.new(transl.outputs['BSDF'], add_bl.inputs[1])
        cur = add_bl.outputs['Shader']
    if params['bands'] >= 3 or has_hair:
        gloss = tree.nodes.new('ShaderNodeBsdfToon')
        gloss.name = gloss.label = 'ToonGlossy'
        gloss.component = 'GLOSSY'
        gloss.inputs['Color'].default_value = highlight_color
        gloss.inputs['Size'].default_value = max(0.02, min(0.5, 1.0 - float(params['highlight_threshold'])))
        gloss.inputs['Smooth'].default_value = (
            max(0.10, float(params['highlight_softness'])) if is_toumeikan else float(params['highlight_softness'])
        )
        gloss.location = (120, -180 + y_offset)
        add_hl = tree.nodes.new('ShaderNodeAddShader')
        add_hl.name = add_hl.label = 'ToonHighlightAdd'
        add_hl.location = (360, 40 + y_offset)
        tree.links.new(cur, add_hl.inputs[0])
        tree.links.new(gloss.outputs['BSDF'], add_hl.inputs[1])
        cur = add_hl.outputs['Shader']
    if has_rim:
        cur = _add_rim_shader(tree, cur, params, rim_color, 520, 40 + y_offset, ridge_guard=ridge_guard, use_smooth_rim_attr=use_smooth_rim_attr)
    return cur


def build_cel_shader(context, material, params):
    """Build an NPR_LIGHT (default 5.3 NPR node group + Cycles fallback), EEVEE_CEL or CYCLES_TOON material."""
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

    if style == 'EEVEE_CEL':
        out = tree.nodes.new('ShaderNodeOutputMaterial')
        out.name = out.label = 'Material Output'
        out.location = (900, 0)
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
        out = tree.nodes.new('ShaderNodeOutputMaterial')
        out.name = out.label = 'Material Output'
        out.location = (900, 0)
        cur = _build_cycles_toon_branch(
            tree, params, base_color, shadow_color, highlight_color, rim_color,
            has_rim=has_rim, has_hair=has_hair, texture_id=texture_id,
        )
        tree.links.new(cur, out.inputs['Surface'])

    else:  # NPR_LIGHT or TOUMEIKAN: Blender 5.3 AngeloNPRStylized node group (EEVEE) + Cycles fallback
        is_toumeikan = (style == 'TOUMEIKAN')
        bands = int(params['bands'])
        s_thr = float(params['shadow_threshold'])
        h_thr = float(params['highlight_threshold'])
        hl_shadow = max(0.38, min(0.86, 0.50 + 0.42 * s_thr))
        mid_strength = (0.38 if is_toumeikan else (0.0 if bands <= 2 else (0.30 if bands == 3 else 0.42)))
        hl_mid = max(hl_shadow + 0.12, min(0.94, 0.52 + 0.40 * h_thr if bands >= 3 else hl_shadow + 0.16))
        spec_strength = 0.42 if has_hair else (0.16 if is_toumeikan else (0.12 if bands >= 3 else 0.06))
        spec_rough = 0.22 if has_hair else (0.34 if is_toumeikan else 0.40)
        term_col = default_terminator_linear(base_color, shadow_color)

        ridge_safe = params.get('ridge_safe_rim')
        ridge_safe = True if (ridge_safe is None and is_toumeikan) else bool(ridge_safe)
        ridge_guard = 0.68 if ridge_safe else 0.0

        backlit_str_raw = params.get('backlit_strength')
        backlit_str = (0.42 if is_toumeikan else 0.0) if backlit_str_raw is None else float(backlit_str_raw)
        backlit_col_raw = params.get('backlit_color')
        backlit_col = list(backlit_col_raw) if backlit_col_raw is not None else [
            min(1.0, base_color[0] * 0.45 + 0.56),
            min(1.0, base_color[1] * 0.42 + 0.53),
            min(1.0, base_color[2] * 0.48 + 0.58),
            1.0,
        ]

        base_link = None
        tex_node = None
        if texture_id is not None or has_hair:
            base_rgb = tree.nodes.new('ShaderNodeRGB')
            base_rgb.name = base_rgb.label = 'BaseColor'
            base_rgb.outputs[0].default_value = tuple(base_color)
            base_rgb.location = (-520, 260)
            diff_col = base_rgb.outputs[0]
            if texture_id is not None:
                diff_col = _add_texture_multiply(tree, diff_col, texture_id, -220, 260)
                tex_node = tree.nodes.get('BaseTexture')
            if has_hair:
                diff_col = _add_hair_specular_color(tree, diff_col, highlight_color, 20, 260)
            base_link = diff_col

        eff_rim_str = float(params['rim_strength']) if has_rim else 0.0
        npr_values = {
            'Base Color': base_color,
            'Shadow Color': shadow_color,
            'Shadow Floor': 0.78 if is_toumeikan else 0.72,
            'AO Factor': 1.0,
            'Shadow Threshold': hl_shadow,
            'Shadow Softness': max(0.14, float(params['shadow_softness'])) if is_toumeikan else float(params['shadow_softness']),
            'Midtone Threshold': hl_mid,
            'Midtone Strength': mid_strength,
            'Terminator Color': term_col,
            'Terminator Width': 0.12 if is_toumeikan else 0.065,
            'Terminator Strength': 0.42 if is_toumeikan else 0.38,
            'Cast Shadow Softness': 0.14 if is_toumeikan else 0.04,
            'Cast Shadow Threshold': 0.45,
            'Cast Shadow Crispness': 0.35 if is_toumeikan else 0.85,
            'Specular Color': highlight_color,
            'Specular Strength': spec_strength,
            'Specular Roughness': spec_rough,
            'Specular Threshold': max(0.45, min(0.86, h_thr * 0.74)),
            'Specular Softness': max(0.10, float(params['highlight_softness'])) if is_toumeikan else float(params['highlight_softness']),
            'Rim Color': rim_color,
            'Rim Strength': eff_rim_str,
            'Rim Threshold': min(0.62, float(params['rim_threshold'])) if is_toumeikan else float(params['rim_threshold']),
            'Rim Softness': max(0.16, float(params['rim_softness'])) if is_toumeikan else float(params['rim_softness']),
            'Rim Light Gating': 0.72 if is_toumeikan else 0.88,
            'Rim Ridge Guard': ridge_guard,
            'Backlit Color': backlit_col,
            'Backlit Strength': backlit_str,
        }
        npr_links = {'Base Color': base_link} if base_link is not None else None
        gnode = instantiate_npr_group(tree, context, values=npr_values, links=npr_links, location=(360, 220), name=NPR_GROUP_NAME)
        if ridge_safe: wire_smooth_rim_normal(tree, gnode, loc=(120, -100))
        cycles_cur = _build_cycles_toon_branch(
            tree, params, base_color, shadow_color, highlight_color, rim_color, has_rim=has_rim,
            has_hair=has_hair, texture_id=texture_id, y_offset=-420, reuse_tex=tex_node, is_toumeikan=is_toumeikan,
            ridge_guard=ridge_guard, backlit_color=backlit_col, backlit_strength=backlit_str, use_smooth_rim_attr=ridge_safe,
        )
        wire_dual_outputs(tree, gnode.outputs['Shader'], cycles_cur, x=880, y=0)
        if is_toumeikan: material['angelo_toumeikan_look'] = True

    material_display_sync.sync(material, material_display_sync.CREATED)
    return len(tree.nodes), len(tree.links)


def build_ink_outline_material(context, name, color):
    """Create a backface-culled, shadowless pure-ink Emission material for EEVEE and Cycles."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    mat.use_backface_culling = True
    if hasattr(mat, 'use_backface_culling_shadow'): mat.use_backface_culling_shadow = True
    if hasattr(mat, 'use_transparent_shadow'): mat.use_transparent_shadow = True
    def _mk(kind, label, loc):
        n = tree.nodes.new(kind); n.name = n.label = label; n.location = loc; return n
    lp, geom = _mk('ShaderNodeLightPath', 'InkLightPath', (-520, 220)), _mk('ShaderNodeNewGeometry', 'InkGeometry', (-520, 20))
    mask = _mk('ShaderNodeMath', 'InkTransparentMask', (-240, 140))
    mask.operation = 'MAXIMUM'; mask.use_clamp = True
    emit = _mk('ShaderNodeEmission', 'InkEmission', (-240, -60))
    emit.inputs['Color'].default_value, emit.inputs['Strength'].default_value = tuple(color), 1.0
    transp = _mk('ShaderNodeBsdfTransparent', 'InkShadowTransparent', (-240, -240))
    transp.inputs['Color'].default_value = (1.0, 1.0, 1.0, 1.0)
    mix = _mk('ShaderNodeMixShader', 'InkShadowBypass', (60, 0))
    out = _mk('ShaderNodeOutputMaterial', 'Material Output', (300, 0))
    for a, b in ((lp.outputs['Is Shadow Ray'], mask.inputs[0]), (geom.outputs['Backfacing'], mask.inputs[1]),
                 (mask.outputs['Value'], mix.inputs['Fac']), (emit.outputs['Emission'], mix.inputs[1]),
                 (transp.outputs['BSDF'], mix.inputs[2]), (mix.outputs['Shader'], out.inputs['Surface'])):
        tree.links.new(a, b)
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat
