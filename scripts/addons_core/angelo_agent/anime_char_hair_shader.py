# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""EEVEE Next + Cycles stylized anime hair angel-ring highlight shader builders.

Split from ``anime_char_shaders.py`` to keep every module cleanly under 500 lines.
Re-exported by ``anime_char_shaders`` so all existing imports stay 100% compatible.
"""

import bpy

from . import material_display_sync
from .action_anime_shaders import _by_id, _ensure_node_tree
from .action_node_graphs import configure_color_ramp
from .anime_npr_shader_group import (
    NPR_GROUP_NAME,
    default_terminator_linear,
    instantiate_npr_group,
    wire_dual_outputs,
)


def _max_masks(tree, a, b, clamp=False):
    node = tree.nodes.new('ShaderNodeMath')
    node.operation = 'MAXIMUM'
    node.use_clamp = clamp
    tree.links.new(a, node.inputs[0])
    tree.links.new(b, node.inputs[1])
    return node.outputs['Value']


def _hair_band_mask(tree, v_eff, center_v, width_v, strength):
    """Smoothstep horizontal angel-ring band mask centered at ``center_v`` with width ``width_v``."""
    diff = tree.nodes.new('ShaderNodeMath')
    diff.operation = 'SUBTRACT'
    diff.inputs[1].default_value = float(center_v)
    tree.links.new(v_eff, diff.inputs[0])

    dist = tree.nodes.new('ShaderNodeMath')
    dist.operation = 'ABSOLUTE'
    tree.links.new(diff.outputs['Value'], dist.inputs[0])

    half_w = max(0.01, 0.5 * float(width_v))
    mr = tree.nodes.new('ShaderNodeMapRange')
    mr.clamp = True
    mr.interpolation_type = 'SMOOTHSTEP'
    mr.inputs['From Min'].default_value = half_w * 0.40
    mr.inputs['From Max'].default_value = half_w
    mr.inputs['To Min'].default_value = float(strength)
    mr.inputs['To Max'].default_value = 0.0
    tree.links.new(dist.outputs['Value'], mr.inputs['Value'])
    return mr.outputs['Result']


def _anisotropic_comb_noise(tree, obj_coord, comb_freq, z_scale):
    """World/object-scale anisotropic 3D noise stretched along hair flow for natural combed streaks."""
    mp = tree.nodes.new('ShaderNodeMapping')
    mp.inputs['Scale'].default_value = (comb_freq, comb_freq, z_scale)
    tree.links.new(obj_coord, mp.inputs['Vector'])
    noise = tree.nodes.new('ShaderNodeTexNoise')
    noise.noise_dimensions = '3D'
    noise.inputs['Scale'].default_value = 1.0
    noise.inputs['Detail'].default_value = 2.5
    noise.inputs['Roughness'].default_value = 0.52
    tree.links.new(mp.outputs['Vector'], noise.inputs['Vector'])
    return noise.outputs['Fac']


def build_stylized_hair_highlight_material(context, name, params, *, srgb_to_linear_rgba):
    """EEVEE Next + Cycles anime hair shader with organic anisotropic shadow-masked angel-ring highlights."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()

    base_s = list(params.get('hair_color', [0.18, 0.24, 0.52, 1.0]))
    tip_raw = params.get('tip_color')
    tip_s = list(tip_raw) if tip_raw is not None else [
        min(1.0, base_s[0] * 1.16 + 0.05), min(1.0, base_s[1] * 1.14 + 0.05), min(1.0, base_s[2] * 1.18 + 0.06), 1.0,
    ]
    root_s = [base_s[0] * 0.72, base_s[1] * 0.72, base_s[2] * 0.78, 1.0]
    sh_raw = params.get('shadow_color')
    sh_s = list(sh_raw) if sh_raw is not None else [
        base_s[0] * 0.54, base_s[1] * 0.52, min(1.0, base_s[2] * 0.66 + 0.04), 1.0,
    ]
    hl_raw = params.get('highlight_color')
    ring_s = list(hl_raw) if hl_raw is not None else [
        min(1.0, base_s[0] * 1.38 + 0.34), min(1.0, base_s[1] * 1.38 + 0.34), min(1.0, base_s[2] * 1.35 + 0.38), 1.0,
    ]

    base_lin = srgb_to_linear_rgba(base_s)
    tip_lin = srgb_to_linear_rgba(tip_s)
    root_lin = srgb_to_linear_rgba(root_s)
    sh_lin = srgb_to_linear_rgba(sh_s)
    ring_lin = srgb_to_linear_rgba(ring_s)

    hl_strength = float(params.get('highlight_strength', params.get('angel_ring_strength', 0.85)))
    band_height = float(params.get('band_height', 0.27))
    band_width = float(params.get('band_width', 0.12))
    comb_breakup = max(0.0, min(1.0, float(params.get('comb_breakup', 0.35))))
    comb_freq = float(params.get('comb_frequency', 14.0))
    view_tilt = float(params.get('view_tilt', 0.22))
    sec_strength = float(params.get('secondary_strength', 0.22))
    proj_mode = str(params.get('projection_mode', 'UV') or 'UV').upper()
    head_center = params.get('head_center') or [0.0, 0.0, 0.0]
    dome_height = max(0.05, float(params.get('dome_height', 0.24)))
    crevice_strength = max(0.0, min(1.0, float(params.get('strand_crevice_strength', 0.0))))

    tc = tree.nodes.new('ShaderNodeTexCoord')
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    tree.links.new(tc.outputs['UV'], sep.inputs['Vector'])
    uv_v_sock = sep.outputs['Y']

    geom = None
    if proj_mode == 'HEAD_DOME':
        geom = tree.nodes.new('ShaderNodeNewGeometry')
        sep_pos = tree.nodes.new('ShaderNodeSeparateXYZ')
        tree.links.new(geom.outputs['Position'], sep_pos.inputs['Vector'])
        dome_mr = tree.nodes.new('ShaderNodeMapRange')
        dome_mr.clamp = True
        head_z = float(head_center[2])
        dome_mr.inputs['From Min'].default_value = head_z - 0.55 * dome_height
        dome_mr.inputs['From Max'].default_value = head_z + 0.55 * dome_height
        dome_mr.inputs['To Min'].default_value = 1.0
        dome_mr.inputs['To Max'].default_value = 0.0
        tree.links.new(sep_pos.outputs['Z'], dome_mr.inputs['Value'])
        v_sock = dome_mr.outputs['Result']
        comb_coord = geom.outputs['Position']
    else:
        v_sock = uv_v_sock
        comb_coord = tc.outputs['Object']

    ombre = tree.nodes.new('ShaderNodeValToRGB')
    configure_color_ramp(ombre, 'LINEAR', 'RGB', [
        [0.0, list(root_lin)], [0.22, list(base_lin)], [0.72, list(base_lin)], [1.0, list(tip_lin)],
    ])
    tree.links.new(uv_v_sock, ombre.inputs['Fac'])

    freq_scale = max(6.0, comb_freq * 1.65)
    n_arc = _anisotropic_comb_noise(tree, comb_coord, freq_scale * 0.42, 0.9)
    n_strands = _anisotropic_comb_noise(tree, comb_coord, freq_scale * 1.25, 1.4)

    arc_c = tree.nodes.new('ShaderNodeMath')
    arc_c.operation = 'SUBTRACT'
    arc_c.inputs[1].default_value = 0.5
    tree.links.new(n_arc, arc_c.inputs[0])

    arc_off = tree.nodes.new('ShaderNodeMath')
    arc_off.operation = 'MULTIPLY'
    arc_off.inputs[1].default_value = comb_breakup * band_width * 0.58
    tree.links.new(arc_c.outputs['Value'], arc_off.inputs[0])

    v_mod = tree.nodes.new('ShaderNodeMath')
    v_mod.operation = 'ADD'
    tree.links.new(v_sock, v_mod.inputs[0])
    tree.links.new(arc_off.outputs['Value'], v_mod.inputs[1])
    v_eff = v_mod.outputs['Value']

    if abs(view_tilt) > 1e-4:
        if geom is None:
            geom = tree.nodes.new('ShaderNodeNewGeometry')
        vdot = tree.nodes.new('ShaderNodeVectorMath')
        vdot.operation = 'DOT_PRODUCT'
        tree.links.new(geom.outputs['Normal'], vdot.inputs[0])
        tree.links.new(geom.outputs['Incoming'], vdot.inputs[1])
        vshift = tree.nodes.new('ShaderNodeMath')
        vshift.operation = 'MULTIPLY_ADD'
        vshift.inputs[1].default_value = view_tilt * 0.14
        vshift.inputs[2].default_value = -view_tilt * 0.07
        tree.links.new(vdot.outputs['Value'], vshift.inputs[0])
        v_tilted = tree.nodes.new('ShaderNodeMath')
        v_tilted.operation = 'ADD'
        tree.links.new(v_eff, v_tilted.inputs[0])
        tree.links.new(vshift.outputs['Value'], v_tilted.inputs[1])
        v_eff = v_tilted.outputs['Value']

    raw_mask = _hair_band_mask(tree, v_eff, band_height, band_width, min(1.0, hl_strength * 0.85))
    if sec_strength > 1e-4:
        sec_mask = _hair_band_mask(
            tree, v_eff, min(0.95, band_height + band_width * 1.15),
            max(0.02, band_width * 0.36), min(1.0, hl_strength * sec_strength * 0.62),
        )
        raw_mask = _max_masks(tree, raw_mask, sec_mask, clamp=True)

    split_mr = tree.nodes.new('ShaderNodeMapRange')
    split_mr.clamp = True
    split_mr.interpolation_type = 'SMOOTHSTEP'
    split_mr.inputs['From Min'].default_value = 0.36 + 0.18 * comb_breakup
    split_mr.inputs['From Max'].default_value = 0.62 - 0.08 * comb_breakup
    split_mr.inputs['To Min'].default_value = max(0.02, 1.0 - 0.98 * comb_breakup)
    split_mr.inputs['To Max'].default_value = 1.0
    tree.links.new(n_strands, split_mr.inputs['Value'])

    mask = tree.nodes.new('ShaderNodeMath')
    mask.operation = 'MULTIPLY'
    mask.use_clamp = True
    tree.links.new(raw_mask, mask.inputs[0])
    tree.links.new(split_mr.outputs['Result'], mask.inputs[1])

    base_color_sock = ombre.outputs['Color']
    if crevice_strength > 1e-4:
        crev_mr = tree.nodes.new('ShaderNodeMapRange')
        crev_mr.clamp = True
        crev_mr.interpolation_type = 'SMOOTHSTEP'
        crev_mr.inputs['From Min'].default_value = 0.24
        crev_mr.inputs['From Max'].default_value = 0.78
        crev_mr.inputs['To Min'].default_value = max(0.55, 1.0 - 0.38 * crevice_strength)
        crev_mr.inputs['To Max'].default_value = 1.0
        tree.links.new(n_strands, crev_mr.inputs['Value'])
        crev_col = tree.nodes.new('ShaderNodeCombineColor')
        for ch in ('Red', 'Green', 'Blue'):
            tree.links.new(crev_mr.outputs['Result'], crev_col.inputs[ch])
        crev_mix = tree.nodes.new('ShaderNodeMix')
        crev_mix.data_type = 'RGBA'
        crev_mix.blend_type = 'MULTIPLY'
        crev_mix.clamp_factor = True
        _by_id(crev_mix.inputs, 'Factor_Float').default_value = 1.0
        tree.links.new(base_color_sock, _by_id(crev_mix.inputs, 'A_Color'))
        tree.links.new(crev_col.outputs['Color'], _by_id(crev_mix.inputs, 'B_Color'))
        base_color_sock = _by_id(crev_mix.outputs, 'Result_Color')

    sh_emit = 0.52
    ring_mix = tree.nodes.new('ShaderNodeMix')
    ring_mix.data_type = 'RGBA'
    ring_mix.clamp_factor = True
    tree.links.new(mask.outputs['Value'], _by_id(ring_mix.inputs, 'Factor_Float'))
    tree.links.new(base_color_sock, _by_id(ring_mix.inputs, 'A_Color'))
    _by_id(ring_mix.inputs, 'B_Color').default_value = ring_lin

    sub_floor = tree.nodes.new('ShaderNodeMix')
    sub_floor.data_type = 'RGBA'
    sub_floor.blend_type = 'SUBTRACT'
    sub_floor.clamp_result = True
    _by_id(sub_floor.inputs, 'Factor_Float').default_value = 1.0
    tree.links.new(_by_id(ring_mix.outputs, 'Result_Color'), _by_id(sub_floor.inputs, 'A_Color'))
    _by_id(sub_floor.inputs, 'B_Color').default_value = (
        sh_lin[0] * sh_emit * 0.78, sh_lin[1] * sh_emit * 0.78, sh_lin[2] * sh_emit * 0.78, 1.0,
    )

    toon = tree.nodes.new('ShaderNodeBsdfToon')
    toon.component = 'DIFFUSE'
    toon.inputs['Size'].default_value = 0.56
    toon.inputs['Smooth'].default_value = 0.05
    tree.links.new(_by_id(sub_floor.outputs, 'Result_Color'), toon.inputs['Color'])

    fill = tree.nodes.new('ShaderNodeEmission')
    fill.inputs['Color'].default_value = sh_lin
    fill.inputs['Strength'].default_value = sh_emit
    add_sh = tree.nodes.new('ShaderNodeAddShader')
    tree.links.new(toon.outputs['BSDF'], add_sh.inputs[0])
    tree.links.new(fill.outputs['Emission'], add_sh.inputs[1])
    cur = add_sh.outputs['Shader']

    if hl_strength > 1e-4:
        spec_col = tree.nodes.new('ShaderNodeMix')
        spec_col.data_type = 'RGBA'
        spec_col.clamp_factor = True
        spec_str = tree.nodes.new('ShaderNodeMath')
        spec_str.operation = 'MULTIPLY'
        spec_str.use_clamp = True
        spec_str.inputs[1].default_value = min(0.95, hl_strength * 0.65)
        tree.links.new(mask.outputs['Value'], spec_str.inputs[0])
        tree.links.new(spec_str.outputs['Value'], _by_id(spec_col.inputs, 'Factor_Float'))
        _by_id(spec_col.inputs, 'A_Color').default_value = (0.0, 0.0, 0.0, 1.0)
        _by_id(spec_col.inputs, 'B_Color').default_value = ring_lin

        glossy = tree.nodes.new('ShaderNodeBsdfToon')
        glossy.component = 'DIFFUSE'
        glossy.inputs['Size'].default_value = 0.44
        glossy.inputs['Smooth'].default_value = 0.08
        tree.links.new(_by_id(spec_col.outputs, 'Result_Color'), glossy.inputs['Color'])

        add_hl = tree.nodes.new('ShaderNodeAddShader')
        tree.links.new(cur, add_hl.inputs[0])
        tree.links.new(glossy.outputs['BSDF'], add_hl.inputs[1])
        cur = add_hl.outputs['Shader']

    # EEVEE output: Blender 5.3 per-light AngeloNPRStylized driven by ombre + anisotropic angel-ring specular.
    hair_spec_str = tree.nodes.new('ShaderNodeMath')
    hair_spec_str.operation = 'MULTIPLY'
    hair_spec_str.use_clamp = True
    hair_spec_str.inputs[1].default_value = min(1.2, max(0.0, hl_strength * 0.85))
    tree.links.new(mask.outputs['Value'], hair_spec_str.inputs[0])

    npr = instantiate_npr_group(
        tree, context,
        values={
            'Shadow Color': sh_lin,
            'Shadow Floor': sh_emit,
            'AO Factor': 1.0,
            'Shadow Threshold': 0.66,
            'Shadow Softness': 0.035,
            'Midtone Threshold': 0.82,
            'Midtone Strength': 0.26,
            'Terminator Color': default_terminator_linear(base_lin, sh_lin),
            'Terminator Width': 0.06,
            'Terminator Strength': 0.30,
            'Cast Shadow Softness': 0.04,
            'Cast Shadow Threshold': 0.45,
            'Cast Shadow Crispness': 0.85,
            'Specular Color': ring_lin,
            'Specular Roughness': 0.24,
            'Specular Threshold': 0.36,
            'Specular Softness': 0.08,
            'Rim Color': ring_lin,
            'Rim Strength': 0.26,
            'Rim Threshold': 0.66,
            'Rim Softness': 0.06,
            'Rim Light Gating': 0.88,
        },
        links={
            'Base Color': _by_id(ring_mix.outputs, 'Result_Color'),
            'Specular Strength': hair_spec_str.outputs['Value'],
        },
        location=(420, 320),
        name=NPR_GROUP_NAME,
    )
    wire_dual_outputs(tree, npr.outputs['Shader'], cur, x=760, y=80)
    mat['angelo_hair_highlight'] = True
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat
